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
WEB_CALLBACK_PATH = "/oauth/mcp/callback"
WEB_CIMD_PATH = "/oauth/mcp-client.json"
DEFAULT_CIMD_URL = "https://useaiblocks.com/oauth/mcp-client.json"
SERVER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_RATE_LIMIT_RE = re.compile(
    r"(?:\b429\b|too many requests|rate[\s_-]?limit|request limit reached|throttl"
    r"|['\"]?(?:code|error_code)['\"]?\s*[:=]\s*(?:4|17|32|613|80004)\b)",
    re.I,
)
_SERVER_CONCURRENCY: dict[str, int] = {"meta": 1, "shopify": 2, "klaviyo": 2}
_DEFAULT_CONCURRENCY = 2
_RATE_LOCK = threading.Lock()
_SERVER_SEMAPHORES: dict[str, threading.BoundedSemaphore] = {}
_RATE_STATE: dict[str, dict[str, Any]] = {}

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
    "google_ads": {
        "id": "google_ads",
        "label": "Google Ads MCP",
        "group": "Ads",
        "url": "",
        "auth": "oauth2",
        "oauth_kind": "dcr",
        "scope_read": "https://www.googleapis.com/auth/adwords",
        "scope_write": "https://www.googleapis.com/auth/adwords",
        "note": "Direct Google Ads remote MCP. Add your remote Google Ads MCP URL to sync Search, Shopping, and PMax with zero AI cost.",
    },
    "ga4": {
        "id": "ga4",
        "label": "Google Analytics (GA4) MCP",
        "group": "Search",
        "url": "",
        "auth": "oauth2",
        "oauth_kind": "dcr",
        "scope_read": "https://www.googleapis.com/auth/analytics.readonly",
        "scope_write": "https://www.googleapis.com/auth/analytics.readonly",
        "note": "Direct GA4 remote MCP. Add your remote GA4 MCP URL to pull daily sessions, funnel drop-off, and attribution with zero AI cost.",
    },
}

# Quick-add presets users can add in 1 click (or customize / paste any remote MCP URL or JSON).
MCP_CATALOG: list[dict[str, Any]] = [
    {
        "id": "open_seo",
        "label": "OpenSEO MCP (every-app/open-seo)",
        "group": "Search",
        "url": "",
        "auth": "bearer",
        "env_key": "OPENSEO_API_KEY",
        "note": "Optional self-hosted OpenSEO remote MCP server (Cloudflare/Docker) for external DataForSEO & SERP workflows.",
    },
    {
        "id": "stripe",
        "label": "Stripe MCP",
        "group": "Store",
        "url": "https://mcp.stripe.com",
        "auth": "oauth2",
        "note": "Official Stripe remote MCP for revenue, payouts, refunds, and subscriptions.",
    },
    {
        "id": "google_ads",
        "label": "Google Ads MCP",
        "group": "Ads",
        "url": "",
        "auth": "oauth2",
        "note": "Paste your Google Ads remote MCP server URL to pull campaign spend and conversions.",
    },
    {
        "id": "google_analytics",
        "label": "Google Analytics (GA4) MCP",
        "group": "Ads",
        "url": "",
        "auth": "oauth2",
        "note": "Paste your GA4 remote MCP URL for sessions, funnel drop-off, and attribution checks.",
    },
    {
        "id": "tiktok_ads",
        "label": "TikTok Ads MCP",
        "group": "Ads",
        "url": "",
        "auth": "bearer",
        "env_key": "TIKTOK_MCP_TOKEN",
        "note": "Paste your TikTok Ads remote MCP URL and API token for cross-channel ad tracking.",
    },
    {
        "id": "hubspot",
        "label": "HubSpot MCP",
        "group": "Messages",
        "url": "https://mcp.hubspot.com",
        "auth": "oauth2",
        "note": "Official HubSpot remote MCP for CRM contacts, lifecycle deals, and campaigns.",
    },
    {
        "id": "slack",
        "label": "Slack MCP",
        "group": "Messages",
        "url": "https://mcp.slack.com/mcp",
        "auth": "oauth2",
        "note": "Official Slack remote MCP for reading alerts and posting team summaries.",
    },
    {
        "id": "notion",
        "label": "Notion MCP",
        "group": "AI",
        "url": "https://mcp.notion.com/mcp",
        "auth": "oauth2",
        "note": "Official Notion remote MCP for creative briefs, SOPs, and brand docs.",
    },
    {
        "id": "posthog",
        "label": "PostHog MCP",
        "group": "Store",
        "url": "https://mcp.posthog.com/mcp",
        "auth": "oauth2",
        "note": "Official PostHog remote MCP for product funnels, cohorts, and experiment data.",
    },
    {
        "id": "linear",
        "label": "Linear MCP",
        "group": "AI",
        "url": "https://mcp.linear.app/mcp",
        "auth": "oauth2",
        "note": "Official Linear remote MCP for tracking creative requests and sprint tasks.",
    },
    {
        "id": "supabase",
        "label": "Supabase MCP",
        "group": "Store",
        "url": "https://mcp.supabase.com/mcp",
        "auth": "oauth2",
        "note": "Official Supabase remote MCP for querying brand order or customer tables.",
    },
    {
        "id": "metabase",
        "label": "Metabase MCP",
        "group": "Store",
        "url": "",
        "auth": "bearer",
        "env_key": "METABASE_API_KEY",
        "note": "Connect your hosted Metabase MCP endpoint using METABASE_API_KEY.",
    },
    {
        "id": "woocommerce",
        "label": "WooCommerce MCP",
        "group": "Store",
        "url": "",
        "auth": "bearer",
        "env_key": "WOO_MCP_TOKEN",
        "note": "Connect a WooCommerce remote MCP endpoint for store orders and stock.",
    },
]

_LOGIN_LOCK = threading.Lock()
_LOGIN_SESSIONS: dict[str, dict[str, Any]] = {}


def catalog() -> list[dict[str, Any]]:
    """Return quick-add remote MCP preset templates."""
    return [dict(item) for item in MCP_CATALOG]


def _server_semaphore(server_id: str) -> threading.BoundedSemaphore:
    sid = str(server_id or "").strip().lower() or "default"
    with _RATE_LOCK:
        sem = _SERVER_SEMAPHORES.get(sid)
        if sem is None:
            limit = _SERVER_CONCURRENCY.get(sid, _DEFAULT_CONCURRENCY)
            sem = threading.BoundedSemaphore(limit)
            _SERVER_SEMAPHORES[sid] = sem
        return sem


def is_rate_limit_error(text: str | None, *, status_code: int | None = None) -> bool:
    """True when an MCP error message or HTTP status indicates a provider rate limit (429 / Meta 17 / 80004)."""
    if status_code == 429:
        return True
    return bool(text and _RATE_LIMIT_RE.search(str(text)))


def _retry_after_seconds(text: str | None, attempt: int, *, base_delay: float = 1.5, max_delay: float = 30.0) -> float:
    m = re.search(r"retry[_ -]?after[\"']?\s*[:=]\s*(\d+(?:\.\d+)?)", str(text or ""), re.I)
    if m:
        try:
            return min(max(float(m.group(1)), 0.5), max_delay)
        except ValueError:
            pass
    return min(base_delay * (2 ** max(attempt, 0)), max_delay)


def _record_rate_limit(server_id: str, wait_s: float) -> None:
    sid = str(server_id or "").strip().lower()
    with _RATE_LOCK:
        st = _RATE_STATE.setdefault(sid, {"hits": 0, "throttled_until": None, "last_hit_at": None})
        st["hits"] = int(st.get("hits") or 0) + 1
        st["last_hit_at"] = _now_iso()
        st["throttled_until"] = round(time.time() + max(wait_s, 0.0), 2)


def rate_limit_snapshot(server_id: str) -> dict[str, Any]:
    sid = str(server_id or "").strip().lower()
    with _RATE_LOCK:
        st = dict(_RATE_STATE.get(sid) or {})
    until = st.get("throttled_until")
    cooldown = max(0.0, round(float(until) - time.time(), 1)) if isinstance(until, (int, float)) else 0.0
    return {
        "hits": int(st.get("hits") or 0),
        "cooldown_seconds": cooldown,
        "last_hit_at": st.get("last_hit_at"),
    }


def agency_dir(root: Path | str | None) -> Path | None:
    """Return the shared `agency/` folder for a brand under `clients/<brand>/`, or None for standalone folders."""
    if not root:
        return None
    p = Path(root).resolve()
    if p.name == "agency":
        return p
    if p.parent.name == "clients":
        return p.parent.parent / "agency"
    return None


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


def _target_root(root: Path | str, scope: str = "brand") -> Path:
    sc = str(scope or "brand").strip().lower()
    if sc == "agency":
        ag = agency_dir(root)
        if ag is None:
            raise ValueError("Agency scope is available only for brands under clients/<brand>/")
        return ag
    if sc != "brand":
        raise ValueError("scope must be 'brand' or 'agency'")
    return Path(root)


def configure_server(
    root: Path | str,
    server_id: str,
    *,
    url: str | None = None,
    auth: str | None = None,
    env_key: str | None = None,
    client_id: str | None = None,
    client_metadata_url: str | None = None,
    label: str | None = None,
    group: str | None = None,
    write_url: str | None = None,
    scope_read: str | None = None,
    scope_write: str | None = None,
    note: str | None = None,
    use_agency_auth: bool | None = None,
    bearer_token: str | None = None,
    headers: dict[str, str] | None = None,
    scope: str = "brand",
    by: str = "owner",
) -> dict[str, Any]:
    """Save or override a remote MCP server entry in `mcp_servers.yaml` (brand or agency scope).

    Secrets (`bearer_token`, `headers`) are stored ONLY in `.mcp_oauth/<id>.json` (chmod 0600,
    gitignored, excluded from R2 and LLM reads) and never written to `mcp_servers.yaml`.
    """
    sid = _clean_server_id(server_id)
    target = _target_root(root, scope)
    cfg = _load_config(target)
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
    if write_url is not None:
        wu = str(write_url).strip()
        if wu and not re.match(r"^https?://", wu, re.I):
            raise ValueError("MCP write_url must start with https:// or http://")
        if wu:
            entry["write_url"] = wu
        else:
            entry.pop("write_url", None)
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
    if client_id is not None:
        cid = str(client_id).strip()
        if cid and (len(cid) > 200 or re.search(r"\s", cid)):
            raise ValueError("client_id must not contain whitespace and must be <= 200 characters")
        if cid:
            entry["client_id"] = cid
        else:
            entry.pop("client_id", None)
    if client_metadata_url is not None:
        cmu = str(client_metadata_url).strip()
        if cmu and not re.match(r"^https://", cmu, re.I):
            raise ValueError("client_metadata_url must start with https://")
        if cmu:
            entry["client_metadata_url"] = cmu
        else:
            entry.pop("client_metadata_url", None)
    if label is not None:
        lbl = str(label).strip()[:80]
        if lbl:
            entry["label"] = lbl
        else:
            entry.pop("label", None)
    if group is not None:
        grp = str(group).strip()[:40]
        if grp:
            entry["group"] = grp
        else:
            entry.pop("group", None)
    if scope_read is not None:
        entry["scope_read"] = str(scope_read).strip()[:400]
    if scope_write is not None:
        entry["scope_write"] = str(scope_write).strip()[:400]
    if note is not None:
        entry["note"] = str(note).strip()[:240]
    if use_agency_auth is not None:
        entry["use_agency_auth"] = bool(use_agency_auth)

    # Store secrets strictly in .mcp_oauth/<sid>.json (never in mcp_servers.yaml)
    clean_headers: dict[str, str] | None = None
    if headers is not None:
        clean_headers = {}
        for hk, hv in headers.items():
            name = str(hk or "").strip()
            val = str(hv or "").strip()
            if not name or not val:
                continue
            if not HEADER_NAME_RE.fullmatch(name):
                raise ValueError(f"Invalid HTTP header name {name!r}")
            if name.lower() == "authorization" and val.lower().startswith("bearer ") and bearer_token is None:
                bearer_token = val[7:].strip()
                if not entry.get("auth") and auth is None:
                    entry["auth"] = "bearer"
                continue
            clean_headers[name] = val

    if bearer_token is not None or clean_headers is not None:
        tp = token_path(target, sid)
        cur = _read_store(tp)
        if bearer_token is not None:
            bt = str(bearer_token).strip()
            if bt:
                cur["bearer_token"] = bt
                cur["connected_at"] = cur.get("connected_at") or _now_iso()
            else:
                cur.pop("bearer_token", None)
        if clean_headers is not None:
            if clean_headers:
                cur["headers"] = clean_headers
                entry["header_names"] = sorted(clean_headers.keys())
            else:
                cur.pop("headers", None)
                entry.pop("header_names", None)
        _write_store(tp, cur)

    entry["updated_at"] = _now_iso()
    entry["updated_by"] = str(by or "owner")[:80]
    servers[sid] = entry
    _save_config(target, cfg)
    return server_spec(Path(root), sid)


def remove_server(root: Path | str, server_id: str, *, scope: str = "brand") -> dict[str, Any]:
    """Remove a custom MCP server (or reset a built-in server override) and delete its stored tokens."""
    sid = _clean_server_id(server_id)
    target = _target_root(root, scope)
    cfg = _load_config(target)
    servers = cfg.get("servers")
    removed_cfg = False
    if isinstance(servers, dict) and sid in servers:
        servers.pop(sid, None)
        _save_config(target, cfg)
        removed_cfg = True
    tp = token_path(target, sid)
    removed_tok = False
    if tp.is_file():
        tp.unlink()
        removed_tok = True
        _schedule_vault_sync(target)
    return {
        "ok": True,
        "server": sid,
        "scope": scope,
        "builtin": sid in BUILTIN_SERVERS,
        "removed_config": removed_cfg,
        "removed_tokens": removed_tok,
    }


def _slug_from_url(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    parts = [p for p in host.split(".") if p and p not in ("www", "mcp", "api", "app", "com", "io", "dev", "ai", "co", "net", "org")]
    raw = parts[0] if parts else (host.replace(".", "_") or "custom_mcp")
    clean = re.sub(r"[^a-z0-9_-]+", "_", raw).strip("_-")[:32]
    return clean if clean and SERVER_ID_RE.fullmatch(clean) else "custom_mcp"


def _normalize_pasted_entry(name_hint: str, obj: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise ValueError("MCP server config must be a JSON object")
    url = str(obj.get("url") or obj.get("serverUrl") or obj.get("endpoint") or obj.get("httpUrl") or "").strip()
    if not url:
        if obj.get("command"):
            raise ValueError(
                f"Server {name_hint or 'custom'} uses a local stdio command ({obj.get('command')}). "
                "Paste a remote Streamable HTTP MCP URL (https://...) for zero-LLM direct MCP."
            )
        raise ValueError(f"Server {name_hint or 'custom'} is missing a remote https:// url")
    if not re.match(r"^https?://", url, re.I):
        raise ValueError(f"Server URL must start with https:// or http:// (got {url[:40]!r})")

    raw_id = str(obj.get("id") or name_hint or _slug_from_url(url)).strip().lower()
    sid = re.sub(r"[^a-z0-9_-]+", "_", raw_id).strip("_-")[:40]
    if not sid or not SERVER_ID_RE.fullmatch(sid):
        sid = _slug_from_url(url)

    label = str(obj.get("label") or obj.get("name") or name_hint or sid.replace("_", " ").replace("-", " ").title()).strip()[:80]
    headers_in = obj.get("headers") if isinstance(obj.get("headers"), dict) else {}
    bearer_token = str(obj.get("bearer_token") or obj.get("api_key") or obj.get("token") or "").strip() or None
    extra_headers: dict[str, str] = {}
    for hk, hv in headers_in.items():
        hname = str(hk or "").strip()
        hval = str(hv or "").strip()
        if not hname or not hval:
            continue
        if hname.lower() == "authorization" and hval.lower().startswith("bearer "):
            bearer_token = bearer_token or hval[7:].strip()
        else:
            extra_headers[hname] = hval

    auth_raw = str(obj.get("auth") or "").strip().lower()
    env_key = str(obj.get("env_key") or "").strip() or None
    if auth_raw in ("oauth2", "bearer", "none"):
        auth_kind = auth_raw
    elif bearer_token or env_key:
        auth_kind = "bearer"
    elif extra_headers:
        auth_kind = "none"
    else:
        auth_kind = "oauth2"

    return {
        "server_id": sid,
        "label": label,
        "group": str(obj.get("group") or "Custom").strip()[:40],
        "url": url,
        "auth": auth_kind,
        "env_key": env_key,
        "bearer_token": bearer_token,
        "headers": extra_headers or None,
        "client_metadata_url": str(obj.get("client_metadata_url") or "").strip() or None,
        "note": str(obj.get("note") or f"Added from pasted MCP config ({urllib.parse.urlsplit(url).hostname or 'remote'}).").strip()[:240],
    }


def parse_mcp_paste(raw_text: str, *, default_id: str | None = None, default_label: str | None = None) -> list[dict[str, Any]]:
    """Parse a pasted MCP URL or JSON snippet (Claude Desktop / Cursor / VS Code / single-server JSON)."""
    txt = str(raw_text or "").strip()
    if not txt:
        raise ValueError("Paste an MCP server URL (https://...) or JSON config snippet.")
    # Strip optional markdown code fences
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I).strip()

    if re.match(r"^https?://\S+$", txt, re.I):
        sid = default_id or _slug_from_url(txt)
        lbl = default_label or sid.replace("_", " ").replace("-", " ").title()
        return [_normalize_pasted_entry(sid, {"id": sid, "label": lbl, "url": txt})]

    try:
        parsed = json.loads(txt)
    except ValueError as exc:
        raise ValueError("Paste either a valid https:// MCP URL or a valid JSON snippet.") from exc

    if not isinstance(parsed, dict):
        raise ValueError("Pasted MCP JSON must be an object.")

    out: list[dict[str, Any]] = []
    # Standard Claude Desktop / Cursor / VS Code wrappers
    for wrapper_key in ("mcpServers", "mcp_servers", "servers"):
        block = parsed.get(wrapper_key)
        if isinstance(block, dict) and block:
            for name, cfg in block.items():
                if isinstance(cfg, dict):
                    out.append(_normalize_pasted_entry(str(name), cfg))
            if out:
                return out

    # Single server object with direct URL
    if any(k in parsed for k in ("url", "serverUrl", "endpoint", "httpUrl", "command")):
        return [_normalize_pasted_entry(default_id or str(parsed.get("id") or parsed.get("name") or ""), parsed)]

    # Bare map of {"stripe": {"url": "..."}}
    for name, cfg in parsed.items():
        if isinstance(cfg, dict) and any(k in cfg for k in ("url", "serverUrl", "endpoint", "httpUrl", "command")):
            out.append(_normalize_pasted_entry(str(name), cfg))
    if out:
        return out

    raise ValueError("Could not find an MCP server URL in the pasted JSON.")


def import_from_paste(
    root: Path | str,
    raw_text: str,
    *,
    scope: str = "brand",
    by: str = "owner",
    default_id: str | None = None,
    default_label: str | None = None,
) -> dict[str, Any]:
    """Parse pasted URL/JSON and save all discovered remote MCP servers safely (secrets in .mcp_oauth/)."""
    entries = parse_mcp_paste(raw_text, default_id=default_id, default_label=default_label)
    saved: list[dict[str, Any]] = []
    for e in entries:
        spec = configure_server(
            root,
            e["server_id"],
            url=e["url"],
            auth=e["auth"],
            env_key=e.get("env_key"),
            client_metadata_url=e.get("client_metadata_url"),
            label=e.get("label"),
            group=e.get("group"),
            note=e.get("note"),
            bearer_token=e.get("bearer_token"),
            headers=e.get("headers"),
            scope=scope,
            by=by,
        )
        saved.append(spec)
    return {"ok": True, "count": len(saved), "servers": saved, "scope": scope}


def server_spec(root: Path | str | None, server_id: str, *, allow_writes: bool = False) -> dict[str, Any]:
    """Resolve effective spec for a built-in, agency-configured, or brand-configured remote MCP server."""
    sid = _clean_server_id(server_id)
    base = dict(BUILTIN_SERVERS.get(sid) or {"id": sid, "label": sid, "group": "Custom", "url": "", "auth": "oauth2"})
    if root:
        root_p = Path(root)
        ag = agency_dir(root_p)
        if ag is not None and ag.resolve() != root_p.resolve():
            ag_cfg = _load_config(ag)
            ag_servers = ag_cfg.get("servers")
            if isinstance(ag_servers, dict) and isinstance(ag_servers.get(sid), dict):
                base.update({k: v for k, v in ag_servers[sid].items() if v is not None})
        cfg = _load_config(root_p)
        servers = cfg.get("servers")
        if isinstance(servers, dict) and isinstance(servers.get(sid), dict):
            base.update({k: v for k, v in servers[sid].items() if v is not None})
    if allow_writes and base.get("write_url"):
        base["url"] = base["write_url"]
    if base.get("oauth_kind") == "cimd" and not base.get("client_metadata_url"):
        base["client_metadata_url"] = resolve_cimd_url(base)
    return base


def list_server_ids(root: Path | str | None) -> list[str]:
    ids = list(BUILTIN_SERVERS.keys())
    if root:
        root_p = Path(root)
        roots_to_check: list[Path] = []
        ag = agency_dir(root_p)
        if ag is not None and ag.resolve() != root_p.resolve():
            roots_to_check.append(ag)
        roots_to_check.append(root_p)
        for rp in roots_to_check:
            cfg = _load_config(rp)
            servers = cfg.get("servers")
            if isinstance(servers, dict):
                for k in servers:
                    ks = str(k).strip().lower()
                    if SERVER_ID_RE.fullmatch(ks) and ks not in ids:
                        ids.append(ks)
    return ids


# ---------------------------------------------------------------------------
# Brand-isolated + optional Agency-shared OAuth token storage (`.mcp_oauth/<id>.json`)
# ---------------------------------------------------------------------------


def oauth_dir(root: Path | str) -> Path:
    return Path(root) / OAUTH_DIR_NAME


def token_path(root: Path | str, server_id: str, *, scope: str = "brand") -> Path:
    sid = _clean_server_id(server_id)
    target = _target_root(root, scope)
    return oauth_dir(target) / f"{sid}.json"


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
    _schedule_vault_sync(path.parent.parent)


def _schedule_vault_sync(target_root: Path) -> None:
    """Push encrypted `.mcp_oauth/` vault to Cloudflare R2 in the background when `AIB_VAULT_KEY` is configured."""
    try:
        from core.cloud import r2_sync

        vkey = r2_sync.vault_key_from_env()
        if vkey is None:
            return
        cfg = r2_sync.SnapshotConfig.from_env()
        if cfg is None:
            return
        scope_id = "agency" if target_root.name == "agency" else target_root.name

        def _push() -> None:
            try:
                r2_sync.push_oauth_vault(target_root, scope_id, cfg, vkey)
            except Exception:
                pass

        threading.Thread(target=_push, name=f"aib-vault-{scope_id}", daemon=True).start()
    except Exception:
        pass


class FileTokenStorage:
    """Brand-isolated persistent TokenStorage for `mcp.client.auth.OAuthClientProvider`."""

    def __init__(
        self,
        root: Path | str,
        server_id: str,
        *,
        static_client_id: str | None = None,
        redirect_uri: str | None = None,
    ) -> None:
        self.root = Path(root)
        self.server_id = _clean_server_id(server_id)
        self.path = token_path(self.root, self.server_id)
        self.static_client_id = str(static_client_id or "").strip() or None
        self.redirect_uri = str(redirect_uri or "").strip() or None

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
        tok_dict = tokens.model_dump(mode="json", exclude_none=True)
        cur["tokens"] = tok_dict
        if tok_dict.get("scope") and not cur.get("scope"):
            cur["scope"] = str(tok_dict["scope"])
        cur["connected_at"] = cur.get("connected_at") or _now_iso()
        cur["refreshed_at"] = _now_iso()
        _write_store(self.path, cur)

    async def get_client_info(self) -> Any:
        from mcp.shared.auth import OAuthClientInformationFull

        if self.static_client_id:
            cb = self.redirect_uri or f"http://127.0.0.1:{DEFAULT_CALLBACK_PORT}/oauth/callback"
            return OAuthClientInformationFull(
                client_id=self.static_client_id,
                redirect_uris=[AnyUrl(cb)],
                grant_types=["authorization_code"],
                response_types=["code"],
                token_endpoint_auth_method="none",
            )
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


def _store_has_oauth(store: dict[str, Any]) -> bool:
    tokens = store.get("tokens")
    return isinstance(tokens, dict) and bool(str(tokens.get("access_token") or "").strip())


def _resolve_oauth_root(root: Path, server_id: str, spec: dict[str, Any]) -> tuple[Path, str]:
    """Return `(effective_root, source)` checking brand store first, then agency shared vault if allowed."""
    brand_store = _read_store(token_path(root, server_id))
    if _store_has_oauth(brand_store):
        return root, "brand"
    if spec.get("use_agency_auth", True) is not False:
        ag = agency_dir(root)
        if ag is not None and ag.resolve() != root.resolve():
            ag_store = _read_store(token_path(ag, server_id))
            if _store_has_oauth(ag_store):
                return ag, "agency"
    return root, "none"


def _bearer_for(root: Path | str, spec: dict[str, Any]) -> str:
    """Resolve Bearer API token: brand `.mcp_oauth`, brand/shared `.env`/env var, then agency `.mcp_oauth`."""
    root_p = Path(root)
    sid = str(spec.get("id") or "").strip().lower()
    if sid and SERVER_ID_RE.fullmatch(sid):
        local_tok = str(_read_store(token_path(root_p, sid)).get("bearer_token") or "").strip()
        if local_tok:
            return local_tok
    env_key = str(spec.get("env_key") or "").strip()
    if env_key:
        val = env_util.get_key(root_p, env_key) or (os.environ.get(env_key) or "").strip()
        if val:
            return val
    if sid and SERVER_ID_RE.fullmatch(sid) and spec.get("use_agency_auth", True) is not False:
        ag = agency_dir(root_p)
        if ag is not None and ag.resolve() != root_p.resolve():
            ag_tok = str(_read_store(token_path(ag, sid)).get("bearer_token") or "").strip()
            if ag_tok:
                return ag_tok
    return ""


def _custom_headers_for(root: Path | str, server_id: str, spec: dict[str, Any]) -> dict[str, str]:
    """Resolve custom secret HTTP headers stored in `.mcp_oauth/<id>.json` (brand first, else agency)."""
    root_p = Path(root)
    local_h = _read_store(token_path(root_p, server_id)).get("headers")
    if isinstance(local_h, dict) and local_h:
        return {str(k): str(v) for k, v in local_h.items() if k and v}
    if spec.get("use_agency_auth", True) is not False:
        ag = agency_dir(root_p)
        if ag is not None and ag.resolve() != root_p.resolve():
            ag_h = _read_store(token_path(ag, server_id)).get("headers")
            if isinstance(ag_h, dict) and ag_h:
                return {str(k): str(v) for k, v in ag_h.items() if k and v}
    return {}


def _auth_source(root: Path, server_id: str, spec: dict[str, Any]) -> str:
    auth_kind = str(spec.get("auth") or "oauth2").lower()
    if auth_kind == "none":
        return "open" if spec.get("url") else "none"
    if auth_kind == "bearer":
        if str(_read_store(token_path(root, server_id)).get("bearer_token") or "").strip():
            return "brand"
        env_key = str(spec.get("env_key") or "").strip()
        if env_key and (env_util.get_key(root, env_key) or (os.environ.get(env_key) or "").strip()):
            return "env"
        if spec.get("use_agency_auth", True) is not False:
            ag = agency_dir(root)
            if ag is not None and ag.resolve() != root.resolve():
                if str(_read_store(token_path(ag, server_id)).get("bearer_token") or "").strip():
                    return "agency"
        return "none"
    _, src = _resolve_oauth_root(root, server_id, spec)
    return src


def has_credentials(root: Path | str | None, server_id: str) -> bool:
    """True when this brand (or shared agency auth) has valid OAuth tokens or Bearer key for `server_id`."""
    if not root:
        return False
    root_p = Path(root)
    spec = server_spec(root_p, server_id)
    if not spec.get("url"):
        return False
    return _auth_source(root_p, server_id, spec) != "none"


def has_write_scope(root: Path | str | None, server_id: str) -> bool:
    """True when the connected server has write permissions (e.g. Meta ads_management to pause/restart/publish)."""
    if not root:
        return False
    root_p = Path(root)
    spec = server_spec(root_p, server_id)
    auth_kind = str(spec.get("auth") or "oauth2").lower()
    if auth_kind != "oauth2":
        return has_credentials(root_p, server_id)
    eff_root, src = _resolve_oauth_root(root_p, server_id, spec)
    if src == "none":
        return False
    store = _read_store(token_path(eff_root, server_id))
    tok_scope = (store.get("tokens") or {}).get("scope") if isinstance(store.get("tokens"), dict) else ""
    scope_txt = str(store.get("scope") or tok_scope or "").lower()
    srv_url = str(store.get("server_url") or "").lower()
    sid = _clean_server_id(server_id)
    if sid == "meta":
        return "ads_management" in scope_txt or "ads_mcp_management" in scope_txt
    if sid == "klaviyo":
        return ("read-only=true" not in srv_url) or ("write" in scope_txt)
    if spec.get("scope_write") and spec.get("scope_write") != spec.get("scope_read"):
        return str(spec["scope_write"]).lower() in scope_txt or "write" in scope_txt
    return True


def is_ready(root: Path | str | None, server_id: str) -> bool:
    """True when direct zero-LLM MCP execution should be used for `(root, server_id)`."""
    if not root or mode(root) != "direct":
        return False
    if not sdk_available():
        return False
    return has_credentials(root, server_id)


def logout(root: Path | str, server_id: str, *, scope: str = "brand") -> dict[str, Any]:
    """Delete stored OAuth/Bearer tokens for a server (brand or agency scope)."""
    sid = _clean_server_id(server_id)
    p = token_path(root, sid, scope=scope)
    removed = False
    if p.is_file():
        p.unlink()
        removed = True
        _schedule_vault_sync(p.parent.parent)
    return {"ok": True, "server": sid, "scope": scope, "removed": removed}


def status(root: Path | str) -> dict[str, Any]:
    """Safe status summary for all direct MCP servers (booleans & metadata only, never token values)."""
    root_p = Path(root)
    ag = agency_dir(root_p)
    cur_mode = mode(root_p)
    sdk_ok = sdk_available()
    servers_out: list[dict[str, Any]] = []
    for sid in list_server_ids(root_p):
        spec = server_spec(root_p, sid)
        auth_kind = str(spec.get("auth") or "oauth2").lower()
        src = _auth_source(root_p, sid, spec)
        eff_root = ag if (src == "agency" and ag is not None) else root_p
        store = _read_store(token_path(eff_root, sid))
        agency_conn = False
        if ag is not None:
            ag_store = _read_store(token_path(ag, sid))
            agency_conn = _store_has_oauth(ag_store) or bool(str(ag_store.get("bearer_token") or "").strip())
        connected = bool(spec.get("url")) and src != "none"
        login_keys = [f"{root_p.resolve()}::{sid}"]
        if ag is not None:
            login_keys.append(f"{ag.resolve()}::{sid}")
        pending: dict[str, Any] = {}
        with _LOGIN_LOCK:
            for lk in login_keys:
                cand = _LOGIN_SESSIONS.get(lk)
                if cand and cand.get("state") in ("starting", "waiting_browser", "failed"):
                    pending = dict(cand)
                    break
        tools = store.get("tools") if isinstance(store.get("tools"), list) else []
        hdrs = store.get("headers") if isinstance(store.get("headers"), dict) else {}
        hdr_names = sorted(str(k) for k in hdrs.keys()) if hdrs else list(spec.get("header_names") or [])
        supports_write = bool(
            (spec.get("scope_write") and spec.get("scope_write") != spec.get("scope_read"))
            or spec.get("write_url")
        )
        rl = rate_limit_snapshot(sid)
        servers_out.append(
            {
                "id": sid,
                "label": spec.get("label") or sid,
                "group": spec.get("group") or "Custom",
                "builtin": sid in BUILTIN_SERVERS,
                "url": spec.get("url") or "",
                "auth": auth_kind,
                "auth_source": src,
                "agency_connected": agency_conn,
                "oauth_kind": spec.get("oauth_kind") or "",
                "client_id": spec.get("client_id") or "",
                "env_key": spec.get("env_key") or "",
                "header_names": hdr_names,
                "connected": connected,
                "ready": bool(cur_mode == "direct" and sdk_ok and connected),
                "supports_write": supports_write,
                "has_write_scope": has_write_scope(root_p, sid) if connected else False,
                "connected_at": store.get("connected_at"),
                "refreshed_at": store.get("refreshed_at"),
                "scope": store.get("scope") or ((store.get("tokens") or {}).get("scope") if isinstance(store.get("tokens"), dict) else "") or "",
                "tools_count": len(tools),
                "tools": tools[:40],
                "note": spec.get("note") or "",
                "rate_limit": rl,
                "login_state": pending.get("state") or "idle",
                "authorize_url": pending.get("authorize_url") if pending.get("state") == "waiting_browser" else None,
                "login_error": pending.get("error") if pending.get("state") == "failed" else None,
            }
        )
    return {
        "mode": cur_mode,
        "sdk_available": sdk_ok,
        "agency_available": ag is not None,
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
    "<p>Sign-in finished. You can close this tab and go back to AI Blocks D2C OS.</p></div>"
    "<script>try{if(window.opener){window.opener.postMessage({type:'aib-mcp-oauth-done'},'*');}"
    "setTimeout(function(){window.close();},1200);}catch(e){}</script></body></html>"
)

_CALLBACK_EXPIRED_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>AI Blocks Sign-In Expired</title>"
    "<style>body{font-family:system-ui,sans-serif;background:#0c1426;color:#eef2ff;display:grid;"
    "place-items:center;height:100vh;margin:0}.card{background:#16213a;border:2px solid #f59e0b;"
    "border-radius:12px;padding:28px 34px;max-width:420px;text-align:center}h1{margin:0 0 10px;"
    "font-size:20px;color:#fff}p{margin:0;color:#b7c2dc;font-size:14px;line-height:1.5}</style>"
    "</head><body><div class='card'><h1>Sign-in session expired</h1>"
    "<p>Go back to AI Blocks D2C OS and click Connect again to start a fresh sign-in.</p></div></body></html>"
)

_WEB_CALLBACK_LOCK = threading.Lock()
_WEB_CALLBACKS_BY_STATE: dict[str, _WebCallback] = {}
_WEB_CALLBACK_WAITERS: list[_WebCallback] = []


def _normalize_origin(raw: str | None) -> str | None:
    txt = str(raw or "").strip()
    if not txt:
        return None
    parsed = urllib.parse.urlsplit(txt)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _is_loopback_origin(origin: str | None) -> bool:
    if not origin:
        return True
    host = (urllib.parse.urlsplit(origin).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _https_public_origin(raw: str | None) -> str | None:
    norm = _normalize_origin(raw)
    if norm and norm.startswith("https://") and not _is_loopback_origin(norm):
        return norm
    return None


def resolve_cimd_url(spec: dict[str, Any], *, origin: str | None = None) -> str | None:
    """Resolve OAuth 2.1 Client ID Metadata Document URL with zero external dependency for HTTPS deployments."""
    explicit = str(spec.get("client_metadata_url") or "").strip()
    if explicit and explicit != DEFAULT_CIMD_URL:
        return explicit
    if spec.get("oauth_kind") != "cimd":
        return explicit or None
    env_override = str(os.environ.get("AIB_MCP_CLIENT_METADATA_URL") or "").strip()
    if env_override:
        return env_override
    pub = _https_public_origin(origin) or _https_public_origin(os.environ.get("AIB_PUBLIC_ORIGIN"))
    if pub:
        return f"{pub}{WEB_CIMD_PATH}"
    return DEFAULT_CIMD_URL


def public_origin_from_headers(headers: Any) -> str | None:
    """Derive the public origin for this self-hosted console from AIB_PUBLIC_ORIGIN or HTTP request headers."""
    env_origin = _normalize_origin(os.environ.get("AIB_PUBLIC_ORIGIN"))
    if env_origin:
        return env_origin
    if headers is None:
        return None
    get_hdr = headers.get if hasattr(headers, "get") else None
    if get_hdr is None:
        return None
    host = str(get_hdr("X-Forwarded-Host") or get_hdr("Host") or "").split(",")[0].strip()
    if not host:
        return None
    proto = str(get_hdr("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    if proto not in ("http", "https"):
        bare_host = host.split(":", 1)[0].lower()
        proto = "http" if bare_host in ("127.0.0.1", "localhost", "::1") else "https"
    return _normalize_origin(f"{proto}://{host}")


def build_client_metadata_document(origin: str) -> dict[str, Any]:
    """Build RFC/MCP OAuth 2.1 Client ID Metadata Document served at `<origin>/oauth/mcp-client.json`."""
    norm = _normalize_origin(origin)
    if not norm:
        raise ValueError(f"Invalid origin for client metadata document: {origin!r}")
    return {
        "client_id": f"{norm}{WEB_CIMD_PATH}",
        "client_name": "AI Blocks D2C OS",
        "client_uri": norm,
        "redirect_uris": [
            f"{norm}{WEB_CALLBACK_PATH}",
            f"http://127.0.0.1:{DEFAULT_CALLBACK_PORT}/oauth/callback",
        ],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }


def handle_client_metadata_request(headers: Any) -> tuple[int, bytes, str]:
    """Serve `GET /oauth/mcp-client.json` unauthenticated for self-hosted OAuth CIMD providers (e.g. Shopify MCP)."""
    origin = public_origin_from_headers(headers) or _normalize_origin(DEFAULT_CIMD_URL) or "https://useaiblocks.com"
    doc = build_client_metadata_document(origin)
    return 200, json.dumps(doc, indent=2).encode("utf-8"), "application/json"


class _WebCallback:
    """In-process OAuth 2.1 callback waiter served on the console's own HTTP/HTTPS origin (`/oauth/mcp/callback`)."""

    def __init__(self, redirect_uri: str) -> None:
        self.redirect_uri = redirect_uri
        self.event = threading.Event()
        self.code: str | None = None
        self.state: str | None = None
        self.iss: str | None = None
        self.error: str | None = None
        self.registered_state: str | None = None
        self.created_at = time.monotonic()

    def start(self) -> None:
        with _WEB_CALLBACK_LOCK:
            _WEB_CALLBACK_WAITERS.append(self)

    def bind_state(self, oauth_state: str | None) -> None:
        st = str(oauth_state or "").strip()
        if not st:
            return
        with _WEB_CALLBACK_LOCK:
            self.registered_state = st
            _WEB_CALLBACKS_BY_STATE[st] = self

    def deliver(
        self, code: str | None, state: str | None, error: str | None = None, iss: str | None = None
    ) -> None:
        self.code = code
        self.state = state
        self.iss = iss
        self.error = error
        self.event.set()

    def wait(self, timeout: float = 180.0) -> tuple[str, str | None]:
        if not self.event.wait(timeout=timeout):
            raise TimeoutError(f"OAuth sign-in timed out after {int(timeout)}s")
        if self.error:
            raise RuntimeError(f"OAuth sign-in refused: {self.error}")
        if not self.code:
            raise RuntimeError("OAuth callback arrived without an authorization code")
        return self.code, self.state

    def close(self) -> None:
        with _WEB_CALLBACK_LOCK:
            if self.registered_state and _WEB_CALLBACKS_BY_STATE.get(self.registered_state) is self:
                _WEB_CALLBACKS_BY_STATE.pop(self.registered_state, None)
            if self in _WEB_CALLBACK_WAITERS:
                _WEB_CALLBACK_WAITERS.remove(self)


def handle_web_oauth_callback(query: dict[str, Any]) -> tuple[int, bytes, str]:
    """Receive `GET /oauth/mcp/callback?code=...&state=...` on the web app / console HTTP server."""
    def _first(key: str) -> str | None:
        val = query.get(key)
        if isinstance(val, list):
            val = val[-1] if val else None
        s = str(val).strip() if val is not None else ""
        return s or None

    code = _first("code")
    state = _first("state")
    iss = _first("iss")
    err = _first("error_description") or _first("error")

    target: _WebCallback | None = None
    now = time.monotonic()
    with _WEB_CALLBACK_LOCK:
        # Prune expired waiters (> 5 min)
        expired = [w for w in _WEB_CALLBACK_WAITERS if (now - w.created_at) > 300.0]
        for w in expired:
            _WEB_CALLBACK_WAITERS.remove(w)
            if w.registered_state and _WEB_CALLBACKS_BY_STATE.get(w.registered_state) is w:
                _WEB_CALLBACKS_BY_STATE.pop(w.registered_state, None)

        if state and state in _WEB_CALLBACKS_BY_STATE:
            target = _WEB_CALLBACKS_BY_STATE.pop(state)
            if target in _WEB_CALLBACK_WAITERS:
                _WEB_CALLBACK_WAITERS.remove(target)
        elif not state and _WEB_CALLBACK_WAITERS:
            target = _WEB_CALLBACK_WAITERS.pop()
            if target.registered_state and _WEB_CALLBACKS_BY_STATE.get(target.registered_state) is target:
                _WEB_CALLBACKS_BY_STATE.pop(target.registered_state, None)

    if target is None:
        return 400, _CALLBACK_EXPIRED_HTML.encode("utf-8"), "text/html"

    target.deliver(code=code, state=state, error=err, iss=iss)
    return 200, _CALLBACK_OK_HTML.encode("utf-8"), "text/html"


class _LoopbackCallback:
    """One-shot loopback HTTP receiver for OAuth 2.1 `?code=...&state=...`."""

    def __init__(self, port: int, *, host_for_uri: str = "127.0.0.1") -> None:
        self.port = port
        self.redirect_uri = f"http://{host_for_uri}:{port}/oauth/callback"
        self.event = threading.Event()
        self.code: str | None = None
        self.state: str | None = None
        self.iss: str | None = None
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
                    parent.iss = (q.get("iss") or [None])[0]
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


def _make_callback_result(code: str, state: str | None, iss: str | None = None) -> Any:
    """Return `AuthorizationCodeResult` on mcp 2.x, or a `(code, state)` tuple on mcp 1.x."""
    try:
        from mcp.shared.auth import AuthorizationCodeResult

        return AuthorizationCodeResult(code=code, state=state, iss=iss)
    except Exception:
        return code, state


def _format_exc(exc: BaseException) -> str:
    """Unwrap Python 3.11+ ExceptionGroup / TaskGroup errors so users see the real underlying failure."""
    cur: BaseException = exc
    while isinstance(cur, BaseExceptionGroup) and cur.exceptions:
        cur = cur.exceptions[0]
    return f"{type(cur).__name__}: {str(cur)[:280]}"


def _new_mcp_http_client(*, headers: dict[str, str], timeout: float, auth: Any) -> Any:
    """Create the async HTTP client expected by the installed `mcp` SDK (`httpx2` on mcp 2.x, `httpx` on mcp 1.x).

    Ensures every outbound request (including bare `httpx2.Request` objects created by `mcp.client.auth` during
    OAuth discovery) carries a `User-Agent` header so endpoints like `www.facebook.com` never redirect to
    `/unsupportedbrowser`.
    """
    async def _ensure_user_agent(request: Any) -> None:
        if "user-agent" not in request.headers:
            request.headers["User-Agent"] = "AI-Blocks-D2C-OS/1.0"

    eff_headers = {"User-Agent": "AI-Blocks-D2C-OS/1.0", **(headers or {})}
    try:
        import httpx2

        kwargs: dict[str, Any] = {
            "timeout": httpx2.Timeout(timeout, read=max(timeout, 120.0)),
            "headers": eff_headers,
            "event_hooks": {"request": [_ensure_user_agent]},
        }
        if auth is not None:
            kwargs["auth"] = auth
        return httpx2.AsyncClient(**kwargs)
    except Exception:
        return httpx.AsyncClient(
            auth=auth,
            headers=eff_headers,
            timeout=httpx.Timeout(timeout, read=max(timeout, 120.0)),
            follow_redirects=True,
            event_hooks={"request": [_ensure_user_agent]},
        )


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
    storage_root: Path | None = None,
) -> Any:
    auth_kind = str(spec.get("auth") or "oauth2").lower()
    headers: dict[str, str] = _custom_headers_for(root, server_id, spec)
    auth: Any = None

    if bearer_override:
        headers["Authorization"] = f"Bearer {bearer_override}"
    elif auth_kind == "bearer":
        tok = _bearer_for(root, spec)
        if not tok:
            ek = spec.get("env_key") or "API_KEY"
            raise RuntimeError(f"Add {ek} or paste an API key to use {spec.get('label') or server_id}")
        headers["Authorization"] = f"Bearer {tok}"
    elif auth_kind == "oauth2":
        from mcp.client.auth import OAuthClientProvider
        from mcp.shared.auth import OAuthClientMetadata

        cb_uri = redirect_uri or f"http://127.0.0.1:{DEFAULT_CALLBACK_PORT}/oauth/callback"
        cb_origin = _normalize_origin(cb_uri)
        eff_scope = scope if scope is not None else str(spec.get("scope_read") or "")
        client_uri_str = _https_public_origin(cb_origin) or _https_public_origin(os.environ.get("AIB_PUBLIC_ORIGIN")) or "https://useaiblocks.com"
        meta = OAuthClientMetadata(
            client_name="AI Blocks D2C OS",
            client_uri=AnyUrl(client_uri_str),
            redirect_uris=[AnyUrl(cb_uri)],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
            scope=eff_scope or None,
        )
        if storage_root is not None:
            eff_root = storage_root
        elif redirect_handler is not None:
            eff_root = root
        else:
            eff_root, _ = _resolve_oauth_root(root, server_id, spec)
        static_cid = str(spec.get("client_id") or "").strip() or None
        if not static_cid and server_id == "meta":
            static_cid = (
                env_util.get_key(root, "META_OAUTH_CLIENT_ID")
                or (os.environ.get("META_OAUTH_CLIENT_ID") or "").strip()
                or None
            )
        storage = FileTokenStorage(eff_root, server_id, static_client_id=static_cid, redirect_uri=cb_uri)
        cimd = None if static_cid else resolve_cimd_url(spec, origin=cb_origin)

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

    return _new_mcp_http_client(headers=headers, timeout=timeout, auth=auth)


def _open_streamable_http(url: str, http_client: Any) -> Any:
    """Open `streamable_http_client` with a generous SSE event limit (Meta Ads MCP tool lists & insights exceed 1 MB)."""
    import inspect
    from mcp.client.streamable_http import streamable_http_client

    kw: dict[str, Any] = {"http_client": http_client}
    try:
        if "max_sse_event_size" in inspect.signature(streamable_http_client).parameters:
            kw["max_sse_event_size"] = 32 * 1024 * 1024
    except (TypeError, ValueError):
        pass
    return streamable_http_client(url, **kw)


async def _login_async(
    root: Path,
    server_id: str,
    *,
    allow_writes: bool = False,
    open_browser: bool = True,
    timeout: float = 180.0,
    scope_target: str = "brand",
    redirect_origin: str | None = None,
    on_authorize_url: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    target = _target_root(root, scope_target)
    spec = server_spec(root, server_id, allow_writes=allow_writes)
    url = str(spec.get("url") or "").strip()
    if not url:
        raise ValueError(f"No MCP server URL configured for {server_id!r}")

    auth_kind = str(spec.get("auth") or "oauth2").lower()
    if auth_kind != "oauth2":
        # Bearer or open MCP server: verify by listing tools directly
        tools = await _list_tools_async(root, server_id, timeout=min(timeout, 45.0))
        p = token_path(target, server_id)
        cur = _read_store(p)
        cur["server_url"] = url
        cur["tools"] = tools
        cur["connected_at"] = cur.get("connected_at") or _now_iso()
        _write_store(p, cur)
        return {"ok": True, "server": server_id, "scope": scope_target, "url": url, "tools": tools, "tools_count": len(tools)}

    eff_origin = _normalize_origin(redirect_origin) or _normalize_origin(os.environ.get("AIB_PUBLIC_ORIGIN"))
    # Meta's Development Mode automatically permits http://localhost:<port>/... without listing it in Valid OAuth
    # Redirect URIs (whereas http://127.0.0.1 triggers "HTTPS is required"). Use localhost for local Meta OAuth.
    if server_id == "meta" and eff_origin and eff_origin.startswith("http://127.0.0.1"):
        eff_origin = "http://localhost" + eff_origin[len("http://127.0.0.1"):]
    web_cb: _WebCallback | None = None
    if eff_origin:
        web_cb = _WebCallback(f"{eff_origin}{WEB_CALLBACK_PATH}")
        cb: _WebCallback | _LoopbackCallback = web_cb
    else:
        port = _pick_callback_port()
        cb = _LoopbackCallback(port, host_for_uri="localhost" if server_id == "meta" else "127.0.0.1")
    cb.start()
    auth_urls: list[str] = []

    async def _redirect(auth_url: str) -> None:
        auth_urls.append(auth_url)
        if web_cb is not None:
            q_state = (urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query).get("state") or [None])[0]
            web_cb.bind_state(q_state)
        if on_authorize_url:
            on_authorize_url(auth_url)
        if open_browser and _is_loopback_origin(eff_origin):
            webbrowser.open(auth_url)

    async def _callback() -> Any:
        code, state = await asyncio.to_thread(cb.wait, timeout)
        return _make_callback_result(code, state, getattr(cb, "iss", None))

    oauth_scope = str(spec.get("scope_write") if allow_writes else spec.get("scope_read") or "")
    try:
        async with _build_http_client(
            root,
            server_id,
            spec,
            timeout=timeout,
            redirect_handler=_redirect,
            callback_handler=_callback,
            redirect_uri=cb.redirect_uri,
            scope=oauth_scope,
            storage_root=target,
        ) as http_client:
            async with _open_streamable_http(url, http_client) as streams:
                read_stream, write_stream = streams[0], streams[1]
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    tool_names = [t.name for t in (listed.tools or [])]
    finally:
        cb.close()

    # Persist discovered tool metadata alongside stored OAuth tokens
    p = token_path(target, server_id)
    cur = _read_store(p)
    cur["server_url"] = url
    cur["scope"] = oauth_scope or ("write" if allow_writes else "read")
    cur["tools"] = tool_names
    cur["connected_at"] = cur.get("connected_at") or _now_iso()
    _write_store(p, cur)
    return {
        "ok": True,
        "server": server_id,
        "scope": scope_target,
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
    scope: str = "brand",
    redirect_origin: str | None = None,
    on_authorize_url: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run the 1-click OAuth 2.1 browser sign-in flow for a remote MCP server (brand or agency scope)."""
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
                scope_target=scope,
                redirect_origin=redirect_origin,
                on_authorize_url=on_authorize_url,
            )
        )
    except Exception as exc:
        msg = _format_exc(exc)
        if "dynamic registration is not available" in msg.lower():
            msg = (
                "Meta Ads MCP rejected automatic registration for this custom client. "
                "Add a Meta Developer App ID as OAuth Client ID in Connections -> Edit Meta Ads MCP "
                "(with your callback URL whitelisted in Facebook Login), or use a read-only META_ACCESS_TOKEN."
            )
        return {"ok": False, "server": server_id, "error": msg}


def start_login(
    root: Path | str,
    server_id: str,
    *,
    allow_writes: bool = False,
    open_browser: bool = True,
    timeout: float = 180.0,
    scope: str = "brand",
    redirect_origin: str | None = None,
) -> dict[str, Any]:
    """Start non-blocking OAuth 2.1 login for Console / Web App UI; returns authorize_url as soon as ready."""
    root_p = Path(root).resolve()
    target = _target_root(root_p, scope).resolve()
    sid = _clean_server_id(server_id)
    spec = server_spec(root_p, sid, allow_writes=allow_writes)
    if str(spec.get("auth") or "oauth2").lower() != "oauth2":
        return login(root_p, sid, allow_writes=allow_writes, open_browser=False, timeout=45.0, scope=scope)

    key = f"{target}::{sid}"
    url_ready = threading.Event()

    with _LOGIN_LOCK:
        _LOGIN_SESSIONS[key] = {
            "state": "starting",
            "authorize_url": None,
            "error": None,
            "scope": scope,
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
            scope=scope,
            redirect_origin=redirect_origin,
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
        "scope": scope,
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


async def _list_tools_detailed_async(root: Path, server_id: str, *, timeout: float = 45.0) -> list[dict[str, Any]]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    spec = server_spec(root, server_id)
    url = str(spec.get("url") or "").strip()
    if not url:
        raise ValueError(f"No URL configured for MCP server {server_id!r}")
    async with _build_http_client(root, server_id, spec, timeout=timeout) as http_client:
        async with _open_streamable_http(url, http_client) as streams:
            read_stream, write_stream = streams[0], streams[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listed = await session.list_tools()
                out: list[dict[str, Any]] = []
                for t in listed.tools or []:
                    schema = getattr(t, "inputSchema", None)
                    out.append(
                        {
                            "name": str(t.name),
                            "description": str(getattr(t, "description", "") or "")[:240],
                            "input_schema": schema if isinstance(schema, dict) else {},
                        }
                    )
                return out


async def _list_tools_async(root: Path, server_id: str, *, timeout: float = 45.0) -> list[str]:
    detailed = await _list_tools_detailed_async(root, server_id, timeout=timeout)
    return [t["name"] for t in detailed]


def list_tools(root: Path | str, server_id: str, *, timeout: float = 45.0) -> dict[str, Any]:
    """List remote MCP tools directly via Python SDK ($0 LLM) and refresh cached tool metadata."""
    if not sdk_available():
        return {"ok": False, "tools": [], "tools_detail": [], "error": "mcp Python SDK not installed"}
    try:
        sid = _clean_server_id(server_id)
        root_p = Path(root)
        detailed = asyncio.run(_list_tools_detailed_async(root_p, sid, timeout=timeout))
        names = [t["name"] for t in detailed]
        # Refresh cached tool names on whichever token store exists
        spec = server_spec(root_p, sid)
        eff_root, src = _resolve_oauth_root(root_p, sid, spec)
        tp = token_path(eff_root if src != "none" else root_p, sid)
        if tp.is_file():
            cur = _read_store(tp)
            cur["tools"] = names
            _write_store(tp, cur)
        return {
            "ok": True,
            "server": sid,
            "tools": names,
            "tools_detail": detailed,
            "tools_count": len(names),
        }
    except Exception as exc:
        return {"ok": False, "server": server_id, "tools": [], "tools_detail": [], "error": _format_exc(exc)}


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
        async with _open_streamable_http(url, http_client) as streams:
            read_stream, write_stream = streams[0], streams[1]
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
    max_retries: int | None = None,
    backoff_base_s: float = 1.5,
    sleep_fn: Callable[[float], None] = time.sleep,
    invoker: Callable[[str, str, dict[str, Any]], tuple[str, Any, bool]] | None = None,
) -> dict[str, Any]:
    """Execute ONE remote MCP tool call directly via Python SDK with zero LLM tokens.

    Read calls automatically back off and retry on provider rate-limit responses (429 / Meta 17 / 80004).
    Write calls (`allow_writes=True`) NEVER auto-retry so a create or budget edit is never sent twice.
    """
    t0 = time.monotonic()
    retries = 0 if allow_writes else (2 if max_retries is None else max(0, int(max_retries)))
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
        "rate_limited": False,
        "retries": 0,
    }
    sem = _server_semaphore(server_id)
    attempt = 0
    while True:
        try:
            with sem:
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
            err_msg = _format_exc(exc)
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if is_rate_limit_error(err_msg, status_code=status_code):
                out["rate_limited"] = True
                wait_s = _retry_after_seconds(err_msg, attempt, base_delay=backoff_base_s)
                _record_rate_limit(server_id, wait_s)
                if attempt < retries:
                    attempt += 1
                    out["retries"] = attempt
                    sleep_fn(wait_s)
                    continue
            out["seconds"] = round(time.monotonic() - t0, 2)
            out["error"] = err_msg
            return out

        out["raw_text"] = raw_text
        out["response"] = parsed
        err_detail = ""
        if is_err or (isinstance(parsed, dict) and parsed.get("error_message")):
            err_detail = str(parsed.get("error_message") if isinstance(parsed, dict) else raw_text)[:300] or "MCP tool returned an error"
            if is_rate_limit_error(err_detail):
                out["rate_limited"] = True
                wait_s = _retry_after_seconds(err_detail, attempt, base_delay=backoff_base_s)
                _record_rate_limit(server_id, wait_s)
                if attempt < retries:
                    attempt += 1
                    out["retries"] = attempt
                    sleep_fn(wait_s)
                    continue
            out["seconds"] = round(time.monotonic() - t0, 2)
            out["error"] = err_detail
            return out

        out["seconds"] = round(time.monotonic() - t0, 2)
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
    page_delay_s: float = 0.15,
    max_retries: int = 2,
    backoff_base_s: float = 1.5,
    max_concurrency: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    from mcp import ClientSession

    spec = server_spec(root, server_id)
    url = str(spec.get("url") or "").strip()
    if not url:
        raise ValueError(f"No URL configured for MCP server {server_id!r}")

    sem = asyncio.Semaphore(max(1, int(max_concurrency)))

    async def _run_one(
        session: Any, idx: int, it: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        item_results: list[dict[str, Any]] = []
        item_calls: list[dict[str, Any]] = []
        item_unmatched: list[dict[str, Any]] = []
        tool_name = str(it["tool"])
        base_args = dict(it.get("args") or {})
        page_num = 1
        cursor: str | None = None
        cursor_key = "cursor"
        async with sem:
            while page_num <= max_pages:
                call_args = dict(base_args)
                if cursor:
                    call_args[cursor_key] = cursor
                attempt = 0
                while True:
                    res = await session.call_tool(tool_name, arguments=call_args)
                    raw_text, parsed, is_err = _extract_mcp_text(res)
                    if (is_err or (isinstance(parsed, dict) and parsed.get("error_message"))) and is_rate_limit_error(raw_text):
                        wait_s = _retry_after_seconds(raw_text, attempt, base_delay=backoff_base_s)
                        _record_rate_limit(server_id, wait_s)
                        if attempt < max_retries:
                            attempt += 1
                            await asyncio.sleep(wait_s)
                            continue
                    break
                ok = bool(raw_text) and not is_err
                item_calls.append({"tool": tool_name, "ok": ok})
                if not ok:
                    item_unmatched.append({"tool": tool_name, "why": raw_text[:200] or "error or empty result"})
                    break
                item_results.append(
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
                if page_delay_s > 0:
                    await asyncio.sleep(page_delay_s)
        return item_results, item_calls, item_unmatched

    async with _build_http_client(root, server_id, spec, timeout=timeout) as http_client:
        async with _open_streamable_http(url, http_client) as streams:
            read_stream, write_stream = streams[0], streams[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                per_item = await asyncio.gather(*(_run_one(session, idx, it) for idx, it in enumerate(items)))

    results: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    for ir, ic, iu in per_item:
        results.extend(ir)
        tool_calls.extend(ic)
        unmatched.extend(iu)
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
            with _server_semaphore(server_id):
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
        out["error"] = _format_exc(exc)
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
# Direct Zero-LLM Google Ads & GA4 MCP Pull Helpers
# ---------------------------------------------------------------------------


def pull_google_ads_mcp(
    root: Path | str,
    *,
    since: str,
    until: str,
    customer_id: str | None = None,
    invoker: Callable[[str, str, dict[str, Any]], tuple[str, Any, bool]] | None = None,
) -> dict[str, Any]:
    """Pull daily Google Ads campaign metrics directly via Google Ads MCP ($0 LLM) and land CSV."""
    import pandas as pd

    from core.connect.ad_channels import GOOGLE_FILE, SPEND_COLUMNS
    from core.connect.landing import merge_rows

    root_p = Path(root)
    gaql = (
        "SELECT segments.date, campaign.id, campaign.name, metrics.cost_micros, "
        "metrics.clicks, metrics.conversions, metrics.conversions_value "
        f"FROM campaign WHERE segments.date BETWEEN '{since}' AND '{until}' "
        "AND metrics.cost_micros > 0"
    )
    args: dict[str, Any] = {"query": gaql, "since": since, "until": until}
    if customer_id:
        args["customer_id"] = re.sub(r"\D+", "", str(customer_id))
    res = call_tool(root_p, "google_ads", "search", args, allow_writes=False, invoker=invoker)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "Google Ads MCP call failed"}

    parsed = res.get("parsed")
    raw_rows: list[dict[str, Any]] = []
    if isinstance(parsed, list):
        raw_rows = [r for r in parsed if isinstance(r, dict)]
    elif isinstance(parsed, dict):
        for k in ("results", "rows", "data", "campaigns"):
            if isinstance(parsed.get(k), list):
                raw_rows = [r for r in parsed[k] if isinstance(r, dict)]
                break

    norm: list[dict[str, Any]] = []
    for r in raw_rows:
        seg = r.get("segments") if isinstance(r.get("segments"), dict) else {}
        camp = r.get("campaign") if isinstance(r.get("campaign"), dict) else {}
        met = r.get("metrics") if isinstance(r.get("metrics"), dict) else {}
        dt = str(seg.get("date") or r.get("date") or "")[:10]
        if not dt:
            continue
        cost_micros = met.get("cost_micros") or met.get("costMicros") or r.get("cost_micros")
        spend = float(cost_micros) / 1e6 if cost_micros is not None else float(r.get("spend") or 0.0)
        norm.append(
            {
                "date": dt,
                "channel": "google_ads",
                "campaign_id": str(camp.get("id") or r.get("campaign_id") or ""),
                "campaign": str(camp.get("name") or r.get("campaign") or ""),
                "spend": round(spend, 2),
                "clicks": int(float(met.get("clicks") or r.get("clicks") or 0)),
                "conversions": round(float(met.get("conversions") or r.get("conversions") or 0.0), 4),
                "conversion_value": round(
                    float(met.get("conversions_value") or met.get("conversionsValue") or r.get("conversion_value") or 0.0),
                    2,
                ),
                "source": "google_ads_mcp",
            }
        )

    df = pd.DataFrame(norm, columns=SPEND_COLUMNS) if norm else pd.DataFrame(columns=SPEND_COLUMNS)
    dest = root_p / GOOGLE_FILE
    stats = (
        {"added": 0, "changed": 0, "dropped": 0, "total": 0}
        if df.empty and not dest.exists()
        else merge_rows(dest, df.astype(str), ["date", "channel", "campaign_id"], window=(since, until), window_col="date")
    )
    return {
        "ok": True,
        "via": "direct_mcp",
        "window": [since, until],
        "rows": len(norm),
        "spend": round(float(df["spend"].sum()) if not df.empty else 0.0, 2),
        **stats,
    }


def pull_ga4_mcp(
    root: Path | str,
    *,
    since: str,
    until: str,
    property_id: str | None = None,
    invoker: Callable[[str, str, dict[str, Any]], tuple[str, Any, bool]] | None = None,
) -> dict[str, Any]:
    """Pull daily GA4 traffic metrics directly via GA4 MCP ($0 LLM) and land `inputs/ga4/traffic_daily.csv`."""
    import csv

    from core.connect.ga4_ingest import GA_DIR, TRAFFIC_COLUMNS

    root_p = Path(root)
    args: dict[str, Any] = {
        "start_date": since,
        "end_date": until,
        "dimensions": ["date", "sessionSourceMedium", "sessionCampaignName"],
        "metrics": ["sessions", "engagedSessions", "addToCarts", "checkouts", "ecommercePurchases", "purchaseRevenue"],
    }
    if property_id:
        args["property_id"] = str(property_id).strip()
    res = call_tool(root_p, "ga4", "run_report", args, allow_writes=False, invoker=invoker)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "GA4 MCP call failed"}

    parsed = res.get("parsed")
    raw_rows: list[dict[str, Any]] = []
    if isinstance(parsed, list):
        raw_rows = [r for r in parsed if isinstance(r, dict)]
    elif isinstance(parsed, dict):
        for k in ("rows", "data", "results"):
            if isinstance(parsed.get(k), list):
                raw_rows = [r for r in parsed[k] if isinstance(r, dict)]
                break

    out_rows: list[dict[str, Any]] = []
    for r in raw_rows:
        dt_raw = str(r.get("date") or "")
        dt = f"{dt_raw[:4]}-{dt_raw[4:6]}-{dt_raw[6:8]}" if len(dt_raw) == 8 and dt_raw.isdigit() else dt_raw[:10]
        if not dt:
            continue
        sm = str(r.get("source_medium") or r.get("sessionSourceMedium") or "(direct) / (none)")
        src, _, med = sm.partition(" / ")
        sess = int(float(r.get("sessions") or 0))
        eng = int(float(r.get("engaged_sessions") or r.get("engagedSessions") or 0))
        out_rows.append(
            {
                "date": dt,
                "source_medium": sm,
                "source": src.strip(),
                "medium": med.strip(),
                "campaign": str(r.get("campaign") or r.get("sessionCampaignName") or ""),
                "ad_content": str(r.get("ad_content") or ""),
                "channel": "meta_paid" if "facebook" in src.lower() or "instagram" in src.lower() else ("google" if "google" in src.lower() else "other"),
                "is_meta_paid": "true" if ("facebook" in src.lower() or "instagram" in src.lower()) else "false",
                "sessions": sess,
                "engaged_sessions": eng,
                "engagement_rate": round(eng / sess, 4) if sess > 0 else 0.0,
                "avg_engagement_s": 0.0,
                "add_to_carts": int(float(r.get("add_to_carts") or r.get("addToCarts") or 0)),
                "checkouts": int(float(r.get("checkouts") or 0)),
                "purchases": int(float(r.get("purchases") or r.get("ecommercePurchases") or 0)),
                "revenue": round(float(r.get("revenue") or r.get("purchaseRevenue") or 0.0), 2),
            }
        )

    dest = root_p / GA_DIR / "traffic_daily.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=TRAFFIC_COLUMNS)
        w.writeheader()
        w.writerows(out_rows)

    return {
        "ok": True,
        "via": "direct_mcp",
        "window": [since, until],
        "rows": len(out_rows),
        "sessions": sum(int(x["sessions"]) for x in out_rows),
        "path": str(dest),
    }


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
    p_in.add_argument("--write", action="store_true", help="Request write scopes (Meta pause/restart/publish or Klaviyo drafts)")
    p_in.add_argument("--agency", action="store_true", help="Save shared agency-level login for all client brands")
    p_in.add_argument("--client-id", default="", help="Optional developer-provided OAuth Client ID (e.g. Meta App ID)")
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

        scope_val = "agency" if getattr(args, "agency", False) else "brand"
        if getattr(args, "client_id", ""):
            configure_server(root, args.server, client_id=args.client_id, scope=scope_val)

        res = login(
            root,
            args.server,
            allow_writes=bool(args.write),
            open_browser=not bool(args.no_browser),
            scope=scope_val,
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
