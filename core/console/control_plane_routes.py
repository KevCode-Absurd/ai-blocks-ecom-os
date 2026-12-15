"""Zero-CLI Control Plane routes (PRD 17, Stages 2-5).

Makes every API key / .env slot, MCP server, data/signal flow node, sync trigger,
and broken-system diagnostic inspectable, testable, and editable directly inside
the D2C OS UI — without opening Claude Code or a terminal.

Endpoints (all under /api/desk/control/*):
  GET  desk/control/health      Unified broken-things scanner for shell pill & banner
  GET  desk/control/env         Grouped .env & API keys (masked previews only; raw secrets never leave server)
  POST desk/control/env/save    Add or update .env keys in clients/<brand>/.env (with .bak)
  POST desk/control/env/delete  Remove a key from clients/<brand>/.env
  POST desk/control/test        Test connectivity/config for an integration or key
  GET  desk/control/mcp         Native in-app MCP server registry (+ imported read-only connector metadata)
  POST desk/control/mcp/save    Add or edit an MCP server in clients/<brand>/config/mcp_servers.json
  POST desk/control/mcp/delete  Remove an MCP server
  POST desk/control/mcp/test    Probe reachability/binary of an MCP server
  GET  desk/control/flow        Live editable Signal & Agent Flow graph (Sources -> Sync -> Warehouse -> Agents -> Comms)
  POST desk/control/flow/node   Save inline edits to a flow node (schedule, enabled, endpoint, etc.)
  POST desk/control/sync        Trigger immediate sync (live, all, vectors, or orchestrator cycle)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import currency as _cur

KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")

# Canonical grouped .env catalog (strictly brand-generic)
ENV_CATALOG: list[dict] = [
    {"name": "META_ACCESS_TOKEN", "group": "Meta Ads", "label": "Meta Marketing API Token", "secret": True, "hint": "Long-lived system user token with ads_read (and ads_management if publishing)."},
    {"name": "META_AD_ACCOUNT_ID", "group": "Meta Ads", "label": "Meta Ad Account ID", "secret": False, "hint": "Format: act_1234567890."},
    {"name": "META_APP_SECRET", "group": "Meta Ads", "label": "Meta App Secret", "secret": True, "hint": "Optional: used for appsecret_proof & token inspection."},
    {"name": "GOOGLE_ADS_DEVELOPER_TOKEN", "group": "Google Ads", "label": "Google Ads Developer Token", "secret": True, "hint": "MCC developer token for Search/PMax sync."},
    {"name": "GOOGLE_ADS_CUSTOMER_ID", "group": "Google Ads", "label": "Google Ads Customer ID", "secret": False, "hint": "10-digit customer ID (e.g. 123-456-7890)."},
    {"name": "GOOGLE_ADS_REFRESH_TOKEN", "group": "Google Ads", "label": "Google OAuth Refresh Token", "secret": True, "hint": "OAuth refresh token for Google Ads API."},
    {"name": "SHOPIFY_STORE_DOMAIN", "group": "Store & Data", "label": "Shopify Store Domain", "secret": False, "hint": "e.g. your-store.myshopify.com."},
    {"name": "SHOPIFY_ACCESS_TOKEN", "group": "Store & Data", "label": "Shopify Admin API Token", "secret": True, "hint": "Admin API read_orders / read_products token."},
    {"name": "METABASE_URL", "group": "Store & Data", "label": "Metabase Base URL", "secret": False, "hint": "HTTPS URL of your Metabase instance."},
    {"name": "METABASE_API_KEY", "group": "Store & Data", "label": "Metabase API Key", "secret": True, "hint": "Metabase API key or session credential."},
    {"name": "SHIPROCKET_EMAIL", "group": "Store & Data", "label": "Shiprocket Account Email", "secret": False, "hint": "Login email for automated RTO & shipment sync."},
    {"name": "SHIPROCKET_PASSWORD", "group": "Store & Data", "label": "Shiprocket API Password", "secret": True, "hint": "API user password for Shiprocket."},
    {"name": "GEMINI_API_KEY", "group": "AI Models", "label": "Gemini API Key", "secret": True, "hint": "Powers Creative Vector Embeddings, Upload Simulator & Neon analysis."},
    {"name": "ANTHROPIC_API_KEY", "group": "AI Models", "label": "Anthropic API Key", "secret": True, "hint": "Optional direct Claude API key for Orchestrator & Comms drafting."},
    {"name": "OPENAI_API_KEY", "group": "AI Models", "label": "OpenAI API Key", "secret": True, "hint": "Optional secondary model key."},
    {"name": "SMTP_HOST", "group": "Comms & Alerts", "label": "SMTP Host", "secret": False, "hint": "Email delivery host for Comms Agent briefs."},
    {"name": "SMTP_USER", "group": "Comms & Alerts", "label": "SMTP Username", "secret": False, "hint": "Sender address or SMTP username."},
    {"name": "SMTP_PASSWORD", "group": "Comms & Alerts", "label": "SMTP Password / App Key", "secret": True, "hint": "App password for SMTP or Resend API key."},
    {"name": "SLACK_WEBHOOK_URL", "group": "Comms & Alerts", "label": "Slack Webhook URL", "secret": True, "hint": "Incoming webhook for daily Orchestrator/Comms alerts."},
    {"name": "WHATSAPP_API_TOKEN", "group": "Comms & Alerts", "label": "WhatsApp Business API Token", "secret": True, "hint": "Token for WhatsApp Cloud API briefs."},
    {"name": "AIB_R2_ACCESS_KEY_ID", "group": "24/7 Cloud", "label": "Cloudflare R2 Access Key ID", "secret": True, "hint": "R2 API token Access Key ID (Object Read & Write) for $0/mo warehouse snapshots."},
    {"name": "AIB_R2_SECRET_ACCESS_KEY", "group": "24/7 Cloud", "label": "Cloudflare R2 Secret Access Key", "secret": True, "hint": "R2 API token Secret Access Key (never leaves this computer/server)."},
    {"name": "AIB_CRON_SECRET", "group": "24/7 Cloud", "label": "Cloud Cron Trigger Secret", "secret": True, "hint": "Shared secret header (X-Cloud-Cron-Secret) authenticating Cloudflare Cron Triggers."},
    {"name": "CLOUDFLARE_TUNNEL_TOKEN", "group": "24/7 Cloud", "label": "Cloudflare Tunnel Token", "secret": True, "hint": "Optional: zero-port HTTPS tunnel token for Oracle Free / Hetzner 24/7 VPS mode."},
]

DEFAULT_MCP_TEMPLATES: list[dict] = [
    {
        "id": "meta-ads-mcp",
        "name": "Meta Ads MCP",
        "domain": "meta_ads",
        "transport": "http",
        "url": "",
        "command": "",
        "args": [],
        "enabled": False,
        "env_keys": ["META_ACCESS_TOKEN", "META_AD_ACCOUNT_ID"],
        "notes": "Connects Meta Ads Specialist Agent to live campaign insights and draft mutations.",
    },
    {
        "id": "shopify-store-mcp",
        "name": "Store / Shopify MCP",
        "domain": "store_commerce",
        "transport": "http",
        "url": "",
        "command": "",
        "args": [],
        "enabled": False,
        "env_keys": ["SHOPIFY_STORE_DOMAIN", "SHOPIFY_ACCESS_TOKEN"],
        "notes": "Connects Store Specialist Agent to live orders, inventory, and SKU margins.",
    },
    {
        "id": "google-ads-mcp",
        "name": "Google Ads MCP",
        "domain": "google_ads",
        "transport": "http",
        "url": "",
        "command": "",
        "args": [],
        "enabled": False,
        "env_keys": ["GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_CUSTOMER_ID"],
        "notes": "Connects Google Ads Specialist Agent to Search, Shopping, and PMax campaigns.",
    },
]


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
                v = v[1:-1]
            if k:
                out[k] = v
    except OSError:
        pass
    return out


def _mask_value(val: str, is_secret: bool) -> str:
    if not val:
        return ""
    if not is_secret:
        if len(val) <= 44:
            return val
        return val[:24] + "…" + val[-12:]
    if len(val) <= 6:
        return "•" * len(val)
    return "••••••••" + val[-4:]


def _write_env_updates(env_path: Path, updates: dict[str, str | None]) -> list[str]:
    """Safely update/delete keys in a brand .env file while preserving comments and other keys."""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    if env_path.exists():
        bak = env_path.with_name(env_path.name + ".bak")
        try:
            shutil.copy2(env_path, bak)
        except OSError:
            pass
        lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        lines = ["# Managed by AI Blocks D2C OS Control Plane"]

    remaining = dict(updates)
    new_lines: list[str] = []
    changed: list[str] = []

    def _fmt(k: str, v: str) -> str:
        safe = v.replace("\r", "").replace("\n", "")
        if any(ch in safe for ch in (" ", "#", '"', "'", "\t")):
            safe = '"' + safe.replace('"', '\\"') + '"'
        return f"{k}={safe}"

    for raw in lines:
        s = raw.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in remaining:
                val = remaining.pop(k)
                changed.append(k)
                if val is None or val == "":
                    continue
                new_lines.append(_fmt(k, val))
                continue
        new_lines.append(raw)

    for k, val in remaining.items():
        if val is None or val == "":
            continue
        changed.append(k)
        new_lines.append(_fmt(k, val))

    env_path.write_text("\n".join(new_lines).rstrip("\n") + "\n", encoding="utf-8")
    return changed


def _workspace_root(root: Path) -> Path:
    # clients/<brand> -> repo root is two levels up when inside clients/
    if root.parent.name == "clients":
        return root.parent.parent
    return root


def _read_mcp_file(root: Path) -> list[dict]:
    p = root / "config" / "mcp_servers.json"
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("servers"), list):
                return [s for s in data["servers"] if isinstance(s, dict)]
            if isinstance(data, list):
                return [s for s in data if isinstance(s, dict)]
        except (OSError, ValueError):
            pass
    return []


def _write_mcp_file(root: Path, servers: list[dict]) -> None:
    p = root / "config" / "mcp_servers.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        try:
            shutil.copy2(p, p.with_name(p.name + ".bak"))
        except OSError:
            pass
    payload = {"updated_at": _now_iso(), "servers": servers}
    p.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _read_flow_overrides(root: Path) -> dict:
    p = root / "config" / "control_plane.json"
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except (OSError, ValueError):
            pass
    return {}


def _write_flow_overrides(root: Path, data: dict) -> None:
    p = root / "config" / "control_plane.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        try:
            shutil.copy2(p, p.with_name(p.name + ".bak"))
        except OSError:
            pass
    data["updated_at"] = _now_iso()
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _build_env_view(root: Path) -> dict:
    brand_env = _parse_env_file(root / ".env")
    ws_env = _parse_env_file(_workspace_root(root) / ".env")
    known_names = {item["name"] for item in ENV_CATALOG}
    items: list[dict] = []

    for meta in ENV_CATALOG:
        name = meta["name"]
        bval = brand_env.get(name, "")
        wval = ws_env.get(name, "")
        oval = os.environ.get(name, "")
        effective = bval or wval or oval
        source = "brand" if bval else ("workspace" if wval else ("process" if oval else "unset"))
        items.append({
            "name": name,
            "group": meta["group"],
            "label": meta["label"],
            "secret": bool(meta["secret"]),
            "hint": meta["hint"],
            "set": bool(effective),
            "source": source,
            "preview": _mask_value(effective, bool(meta["secret"])) if effective else "",
            "length": len(effective),
            "editable_in_brand": True,
            "custom": False,
        })

    # Include any extra custom keys stored in brand .env
    for k in sorted(brand_env.keys()):
        if k in known_names:
            continue
        v = brand_env[k]
        looks_secret = any(tok in k for tok in ("KEY", "TOKEN", "SECRET", "PASS", "WEBHOOK", "AUTH"))
        items.append({
            "name": k,
            "group": "Custom",
            "label": k.replace("_", " ").title(),
            "secret": looks_secret,
            "hint": "Custom environment variable saved in this brand's .env.",
            "set": bool(v),
            "source": "brand",
            "preview": _mask_value(v, looks_secret) if v else "",
            "length": len(v),
            "editable_in_brand": True,
            "custom": True,
        })

    groups = []
    seen: list[str] = []
    for it in items:
        if it["group"] not in seen:
            seen.append(it["group"])
    for g in seen:
        g_items = [x for x in items if x["group"] == g]
        groups.append({
            "name": g,
            "set_count": sum(1 for x in g_items if x["set"]),
            "total": len(g_items),
            "items": g_items,
        })

    return {
        "env_file": str((root / ".env").name),
        "set_count": sum(1 for x in items if x["set"]),
        "total": len(items),
        "groups": groups,
        "items": items,
    }


def _probe_mcp_server(srv: dict) -> dict:
    t0 = time.perf_counter()
    transport = str(srv.get("transport") or "http").lower()
    if transport in ("http", "sse"):
        url = str(srv.get("url") or "").strip()
        if not url:
            return {"ok": False, "status": "misconfigured", "detail": "No URL configured yet.", "latency_ms": 0}
        if not (url.startswith("http://") or url.startswith("https://")):
            return {"ok": False, "status": "misconfigured", "detail": "URL must start with http:// or https://.", "latency_ms": 0}
        if os.environ.get("ECOMOS_AI_OFF") == "1":
            return {"ok": True, "status": "configured", "detail": "Valid URL format (offline mode — network probe skipped).", "latency_ms": 1}
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "AIBlocks-D2C-OS/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                return {"ok": True, "status": "connected", "detail": f"Reachable (HTTP {resp.status}).", "latency_ms": ms}
        except urllib.error.HTTPError as e:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            # 401/403/405 still proves server is alive and reachable
            if e.code in (401, 403, 405):
                return {"ok": True, "status": "reachable", "detail": f"Server reachable (HTTP {e.code}; auth/POST required at call time).", "latency_ms": ms}
            return {"ok": False, "status": "error", "detail": f"HTTP {e.code}: {e.reason}", "latency_ms": ms}
        except Exception as e:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            return {"ok": False, "status": "unreachable", "detail": str(e)[:180], "latency_ms": ms}

    # stdio transport
    cmd = str(srv.get("command") or "").strip()
    if not cmd:
        return {"ok": False, "status": "misconfigured", "detail": "No command configured for stdio MCP server.", "latency_ms": 0}
    resolved = shutil.which(cmd) or (cmd if Path(cmd).exists() else None)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    if resolved:
        return {"ok": True, "status": "ready", "detail": f"Executable found: {Path(resolved).name}", "latency_ms": ms}
    return {"ok": False, "status": "missing_binary", "detail": f"Command '{cmd}' was not found on PATH.", "latency_ms": ms}


def _build_mcp_view(root: Path) -> dict:
    saved = _read_mcp_file(root)
    if not saved:
        # Expose non-persisted starter templates so user can configure with 1 click
        servers = [dict(t, status="unconfigured", last_checked=None, last_error="", is_template=True) for t in DEFAULT_MCP_TEMPLATES]
    else:
        servers = [dict(s, is_template=False) for s in saved]

    # Also surface any cached external connector status as read-only reference
    imported: list[dict] = []
    cache_p = root / "outputs" / "console" / "claude_connectors.json"
    if cache_p.exists():
        try:
            c = json.loads(cache_p.read_text(encoding="utf-8"))
            for item in (c.get("connectors") or []):
                if isinstance(item, dict) and item.get("name"):
                    imported.append({
                        "name": item.get("name"),
                        "status": item.get("status") or "unknown",
                        "kind": item.get("kind") or "external",
                    })
        except (OSError, ValueError):
            pass

    enabled_n = sum(1 for s in servers if s.get("enabled"))
    broken_n = sum(1 for s in servers if s.get("enabled") and s.get("status") in ("error", "unreachable", "misconfigured", "missing_binary"))
    return {
        "servers": servers,
        "imported": imported,
        "enabled_count": enabled_n,
        "broken_count": broken_n,
        "config_file": "config/mcp_servers.json",
    }


def _scan_health(root: Path) -> dict:
    """Fast unified broken-things scanner across data freshness, keys, MCPs, and warehouse."""
    issues: list[dict] = []
    ok_checks = 0

    # 1. Warehouse & source freshness
    wh = root / "warehouse.duckdb"
    if not wh.exists():
        issues.append({
            "id": "wh_missing",
            "severity": "broken",
            "area": "Warehouse",
            "title": "Brand warehouse not built yet",
            "detail": "warehouse.duckdb does not exist yet. Connect a source and run Sync Now.",
            "fix_tab": "flow",
            "fix_target": "sync",
            "fix_label": "Run Sync Now",
        })
    else:
        ok_checks += 1
        try:
            from core.console import sync_desk
            fresh = sync_desk._source_freshness(root)
            srcs = fresh.get("sources") or {}
            for sk, sv in srcs.items():
                if not isinstance(sv, dict):
                    continue
                lag = sv.get("days_behind")
                latest = sv.get("latest")
                if latest and isinstance(lag, int) and lag > 1:
                    issues.append({
                        "id": f"stale_{sk}",
                        "severity": "warn" if lag <= 5 else "broken",
                        "area": sv.get("label") or sk,
                        "title": f"{sv.get('label', sk)} is {lag} days behind",
                        "detail": f"Latest synced day is {latest}. Trigger a live sync to pull recent days.",
                        "fix_tab": "flow",
                        "fix_target": f"src_{sk}",
                        "fix_label": "Sync Now",
                    })
                elif latest:
                    ok_checks += 1
        except Exception:
            pass

    # 2. Creative Vector Space index
    vec_db = root / "outputs" / "sim_v2" / "vectors.duckdb"
    if vec_db.exists():
        ok_checks += 1
    else:
        issues.append({
            "id": "vectors_unbuilt",
            "severity": "warn",
            "area": "Simulator",
            "title": "Creative Vector Index not built yet",
            "detail": "Open the Simulator or click Rebuild Vectors to embed your creatives.",
            "fix_tab": "flow",
            "fix_target": "vectors",
            "fix_label": "Build Vectors",
        })

    # 3. Critical .env keys
    env_view = _build_env_view(root)
    by_key = {x["name"]: x for x in env_view["items"]}
    if not by_key.get("GEMINI_API_KEY", {}).get("set"):
        issues.append({
            "id": "key_gemini",
            "severity": "warn",
            "area": "AI Models",
            "title": "GEMINI_API_KEY not set",
            "detail": "Simulator falls back to offline TF-IDF embeddings instead of Gemini 768d + Neon creative analysis.",
            "fix_tab": "env",
            "fix_target": "GEMINI_API_KEY",
            "fix_label": "Add Key",
        })
    else:
        ok_checks += 1

    if not by_key.get("META_ACCESS_TOKEN", {}).get("set"):
        issues.append({
            "id": "key_meta",
            "severity": "warn",
            "area": "Meta Ads",
            "title": "META_ACCESS_TOKEN not configured",
            "detail": "Live intraday pulls and direct draft staging need a Meta token in .env (or a connected Meta MCP).",
            "fix_tab": "env",
            "fix_target": "META_ACCESS_TOKEN",
            "fix_label": "Set Token",
        })
    else:
        ok_checks += 1

    # 4. Enabled MCP servers health
    mcp_view = _build_mcp_view(root)
    for srv in mcp_view["servers"]:
        if not srv.get("enabled"):
            continue
        st = srv.get("status")
        if st in ("error", "unreachable", "misconfigured", "missing_binary"):
            issues.append({
                "id": f"mcp_{srv.get('id')}",
                "severity": "broken",
                "area": "MCP Server",
                "title": f"MCP '{srv.get('name')}' is {st}",
                "detail": srv.get("last_error") or "Server failed its last health probe.",
                "fix_tab": "mcp",
                "fix_target": srv.get("id"),
                "fix_label": "Edit MCP",
            })
        else:
            ok_checks += 1

    broken_n = sum(1 for x in issues if x["severity"] == "broken")
    warn_n = sum(1 for x in issues if x["severity"] == "warn")
    overall = "broken" if broken_n > 0 else ("warn" if warn_n > 0 else "ok")
    summary = (
        f"{broken_n} broken · {warn_n} warning{'s' if warn_n != 1 else ''}" if broken_n
        else (f"{warn_n} item{'s' if warn_n != 1 else ''} to check" if warn_n else "All systems healthy")
    )
    return {
        "checked_at": _now_iso(),
        "overall": overall,
        "broken_count": broken_n,
        "warn_count": warn_n,
        "ok_count": ok_checks,
        "summary": summary,
        "issues": issues,
    }


def _build_flow_graph(root: Path) -> dict:
    overrides = _read_flow_overrides(root)
    node_cfg = overrides.get("nodes") if isinstance(overrides.get("nodes"), dict) else {}
    env_view = _build_env_view(root)
    by_key = {x["name"]: x for x in env_view["items"]}
    mcp_view = _build_mcp_view(root)

    fresh_sources = {}
    try:
        from core.console import sync_desk
        fresh = sync_desk._source_freshness(root)
        fresh_sources = fresh.get("sources") or {}
    except Exception:
        fresh = {}

    meta_f = fresh_sources.get("meta") or {}
    store_f = fresh_sources.get("store") or {}
    vec_exists = (root / "outputs" / "sim_v2" / "vectors.duckdb").exists()
    wh_exists = (root / "warehouse.duckdb").exists()

    def _status_from_lag(info: dict, has_key: bool) -> str:
        if info.get("latest"):
            lag = info.get("days_behind")
            if isinstance(lag, int) and lag > 5:
                return "broken"
            if isinstance(lag, int) and lag > 1:
                return "warn"
            return "ok"
        return "warn" if has_key else "off"

    enabled_mcps = [s for s in mcp_view["servers"] if s.get("enabled")]
    mcp_broken = any(s.get("status") in ("error", "unreachable", "misconfigured", "missing_binary") for s in enabled_mcps)

    stages = [
        {
            "id": "sources",
            "label": "1 · Data Sources & MCPs",
            "nodes": [
                {
                    "id": "src_meta",
                    "label": "Meta Ads",
                    "status": _status_from_lag(meta_f, bool(by_key.get("META_ACCESS_TOKEN", {}).get("set"))),
                    "metric": meta_f.get("latest") or "Not synced",
                    "sub": f"{meta_f.get('days_behind', 0)}d lag" if meta_f.get("latest") else "Set META_ACCESS_TOKEN",
                    "config": {
                        "enabled": node_cfg.get("src_meta", {}).get("enabled", True),
                        "schedule": node_cfg.get("src_meta", {}).get("schedule", "Every 2h + 00:30 daily"),
                        "route": node_cfg.get("src_meta", {}).get("route", "Direct API / MCP"),
                        "env_keys": ["META_ACCESS_TOKEN", "META_AD_ACCOUNT_ID"],
                    },
                    "sync_action": "live",
                },
                {
                    "id": "src_store",
                    "label": "Store & COGS",
                    "status": _status_from_lag(store_f, bool(by_key.get("SHOPIFY_ACCESS_TOKEN", {}).get("set") or by_key.get("METABASE_API_KEY", {}).get("set"))),
                    "metric": store_f.get("latest") or "Not synced",
                    "sub": f"{store_f.get('days_behind', 0)}d lag" if store_f.get("latest") else "Shopify / Metabase / CSV",
                    "config": {
                        "enabled": node_cfg.get("src_store", {}).get("enabled", True),
                        "schedule": node_cfg.get("src_store", {}).get("schedule", "00:30 daily"),
                        "route": node_cfg.get("src_store", {}).get("route", "Metabase / Shopify"),
                        "env_keys": ["SHOPIFY_STORE_DOMAIN", "SHOPIFY_ACCESS_TOKEN", "METABASE_URL", "METABASE_API_KEY"],
                    },
                    "sync_action": "all",
                },
                {
                    "id": "src_google",
                    "label": "Google Ads",
                    "status": "ok" if by_key.get("GOOGLE_ADS_DEVELOPER_TOKEN", {}).get("set") else "off",
                    "metric": "Connected" if by_key.get("GOOGLE_ADS_DEVELOPER_TOKEN", {}).get("set") else "Optional",
                    "sub": "Search, Shopping & PMax",
                    "config": {
                        "enabled": node_cfg.get("src_google", {}).get("enabled", False),
                        "schedule": node_cfg.get("src_google", {}).get("schedule", "01:00 daily"),
                        "route": node_cfg.get("src_google", {}).get("route", "Google Ads API / MCP"),
                        "env_keys": ["GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_CUSTOMER_ID"],
                    },
                    "sync_action": "all",
                },
                {
                    "id": "src_mcp",
                    "label": "MCP Servers",
                    "status": "broken" if mcp_broken else ("ok" if enabled_mcps else "off"),
                    "metric": f"{len(enabled_mcps)} active",
                    "sub": "Native in-app MCP registry",
                    "config": {
                        "enabled": True,
                        "schedule": "On-demand + agent calls",
                        "route": "HTTP / SSE / Stdio",
                        "env_keys": [],
                    },
                    "sync_action": "mcp",
                },
            ],
        },
        {
            "id": "warehouse",
            "label": "2 · Warehouse & Vector DNA",
            "nodes": [
                {
                    "id": "wh_duckdb",
                    "label": "Brand Warehouse",
                    "status": "ok" if wh_exists else "broken",
                    "metric": "warehouse.duckdb" if wh_exists else "Missing",
                    "sub": "Daily truth · orders · ads · COGS",
                    "config": {
                        "enabled": True,
                        "schedule": node_cfg.get("wh_duckdb", {}).get("schedule", "Rebuilt on every sync"),
                        "route": "Local DuckDB",
                        "env_keys": [],
                    },
                    "sync_action": "all",
                },
                {
                    "id": "vec_space",
                    "label": "Creative Vector Space",
                    "status": "ok" if vec_exists else "warn",
                    "metric": "vectors.duckdb" if vec_exists else "Unbuilt",
                    "sub": "Dual Semantic × Performance 768d",
                    "config": {
                        "enabled": True,
                        "schedule": node_cfg.get("vec_space", {}).get("schedule", "Auto-refresh after sync"),
                        "route": "Gemini 768d / Offline TF-IDF",
                        "env_keys": ["GEMINI_API_KEY"],
                    },
                    "sync_action": "vectors",
                },
            ],
        },
        {
            "id": "specialists",
            "label": "3 · Specialist Agents",
            "nodes": [
                {"id": "ag_meta", "label": "Meta Ads Agent", "status": "ok", "metric": "Active", "sub": "Audits spend, ROAS & fatigue", "config": {"enabled": True, "schedule": "Daily 07:00"}, "sync_action": "agents"},
                {"id": "ag_google", "label": "Google Ads Agent", "status": "ok" if by_key.get("GOOGLE_ADS_DEVELOPER_TOKEN", {}).get("set") else "off", "metric": "Standby", "sub": "Search/PMax waste & scale", "config": {"enabled": True, "schedule": "Daily 07:05"}, "sync_action": "agents"},
                {"id": "ag_store", "label": "Store & Profit Agent", "status": "ok", "metric": "Active", "sub": "Margins, stockouts & RTO", "config": {"enabled": True, "schedule": "Daily 07:05"}, "sync_action": "agents"},
                {"id": "ag_sim", "label": "Simulator Oracle", "status": "ok" if vec_exists else "warn", "metric": "Forecasts", "sub": "Scores every action 30d/90d", "config": {"enabled": True, "schedule": "Inline per proposal"}, "sync_action": "agents"},
            ],
        },
        {
            "id": "orchestrator",
            "label": "4 · Orchestrator",
            "nodes": [
                {
                    "id": "ag_orch",
                    "label": "Orchestrator Agent",
                    "status": "ok",
                    "metric": f"Ranks by {_cur.sym().strip()} impact",
                    "sub": "Merges specialists + Simulator scores",
                    "config": {
                        "enabled": node_cfg.get("ag_orch", {}).get("enabled", True),
                        "schedule": node_cfg.get("ag_orch", {}).get("schedule", "Daily 07:15 + EOD 21:00"),
                        "route": "Economic Priority Engine",
                        "env_keys": ["GEMINI_API_KEY", "ANTHROPIC_API_KEY"],
                    },
                    "sync_action": "agents",
                },
            ],
        },
        {
            "id": "comms",
            "label": "5 · Comms & Delivery",
            "nodes": [
                {
                    "id": "ag_comms",
                    "label": "Comms Agent",
                    "status": "ok",
                    "metric": "Role-routed",
                    "sub": "Founder · Meta Buyer · Google Buyer",
                    "config": {
                        "enabled": node_cfg.get("ag_comms", {}).get("enabled", True),
                        "schedule": node_cfg.get("ag_comms", {}).get("schedule", "Daily 07:30 + EOD 21:15"),
                        "route": node_cfg.get("ag_comms", {}).get("route", "In-App + Email/Slack/WhatsApp"),
                        "env_keys": ["SMTP_HOST", "SLACK_WEBHOOK_URL", "WHATSAPP_API_TOKEN"],
                    },
                    "sync_action": "agents",
                },
            ],
        },
    ]

    return {
        "updated_at": _now_iso(),
        "stages": stages,
        "edges": [
            ["src_meta", "wh_duckdb"], ["src_store", "wh_duckdb"], ["src_google", "wh_duckdb"], ["src_mcp", "wh_duckdb"],
            ["wh_duckdb", "vec_space"],
            ["wh_duckdb", "ag_meta"], ["wh_duckdb", "ag_google"], ["wh_duckdb", "ag_store"], ["vec_space", "ag_sim"],
            ["ag_meta", "ag_orch"], ["ag_google", "ag_orch"], ["ag_store", "ag_orch"], ["ag_sim", "ag_orch"],
            ["ag_orch", "ag_comms"],
        ],
    }


@route_get("desk/control/health")
def get_health(root: Path, q: dict, ctx: dict) -> dict:
    return _scan_health(root)


scan_health = _scan_health


@route_get("desk/control/env")
def get_env(root: Path, q: dict, ctx: dict) -> dict:
    return _build_env_view(root)


@route_post("desk/control/env/save", role="owner", write=True)
def save_env(root: Path, body: dict, ctx: dict) -> dict:
    updates_raw = body.get("updates")
    if isinstance(updates_raw, dict):
        pairs = updates_raw
    elif body.get("key"):
        pairs = {str(body.get("key")): str(body.get("value") or "")}
    else:
        raise ValueError("Provide 'key' and 'value' or an 'updates' dict.")

    clean: dict[str, str | None] = {}
    for k, v in pairs.items():
        ks = str(k).strip().upper()
        if not KEY_RE.match(ks):
            raise ValueError(f"Invalid key name '{k}'. Use uppercase letters, digits, and underscores.")
        clean[ks] = None if v is None else str(v).strip()

    before_env = _parse_env_file(root / ".env")
    rollback_updates = {k: before_env.get(k) for k in clean}
    changed = _write_env_updates(root / ".env", clean)
    try:
        from core.console import os_hub_routes
        os_hub_routes.record_audit(
            root,
            actor=ctx.get("by", "owner"),
            kind="env_save",
            target=", ".join(changed) or "env",
            summary=f"Updated .env keys: {', '.join(changed)}",
            before={k: bool(before_env.get(k)) for k in clean},
            after={k: bool(v) for k, v in clean.items()},
            rollback={"type": "env_restore", "updates": rollback_updates},
        )
    except Exception:
        pass
    return {"ok": True, "changed": changed, "env": _build_env_view(root)}


@route_post("desk/control/env/delete", role="owner", write=True)
def delete_env(root: Path, body: dict, ctx: dict) -> dict:
    key = str(body.get("key") or "").strip().upper()
    if not KEY_RE.match(key):
        raise ValueError("Invalid key name.")
    changed = _write_env_updates(root / ".env", {key: None})
    return {"ok": True, "deleted": key, "changed": changed, "env": _build_env_view(root)}


@route_post("desk/control/test", role="owner", write=False)
def test_integration(root: Path, body: dict, ctx: dict) -> dict:
    target = str(body.get("target") or "").strip().lower()
    env_view = _build_env_view(root)
    by_key = {x["name"]: x for x in env_view["items"]}
    t0 = time.perf_counter()

    def _done(ok: bool, detail: str) -> dict:
        return {"ok": ok, "target": target, "detail": detail, "latency_ms": round((time.perf_counter() - t0) * 1000, 1), "tested_at": _now_iso()}

    if target in ("gemini", "ai", "gemini_api_key"):
        if not by_key.get("GEMINI_API_KEY", {}).get("set"):
            return _done(False, "GEMINI_API_KEY is not set.")
        return _done(True, f"GEMINI_API_KEY is configured ({by_key['GEMINI_API_KEY']['preview']}). Ready for embeddings & Neon analysis.")
    if target in ("meta", "meta_ads", "meta_access_token"):
        if not by_key.get("META_ACCESS_TOKEN", {}).get("set"):
            return _done(False, "META_ACCESS_TOKEN is missing.")
        has_acct = by_key.get("META_AD_ACCOUNT_ID", {}).get("set")
        return _done(True, f"Meta token set ({by_key['META_ACCESS_TOKEN']['preview']})" + (" + Ad Account ID set." if has_acct else " — add META_AD_ACCOUNT_ID to target your account."))
    if target in ("google", "google_ads", "google_ads_developer_token"):
        if not by_key.get("GOOGLE_ADS_DEVELOPER_TOKEN", {}).get("set"):
            return _done(False, "GOOGLE_ADS_DEVELOPER_TOKEN is missing.")
        return _done(True, "Google Ads developer token is configured.")
    if target in ("store", "shopify", "metabase"):
        if by_key.get("SHOPIFY_ACCESS_TOKEN", {}).get("set") or by_key.get("METABASE_API_KEY", {}).get("set"):
            return _done(True, "Store/warehouse credentials are configured.")
        return _done(False, "Neither Shopify nor Metabase credentials are set.")
    if target in ("comms", "email", "slack", "whatsapp"):
        if any(by_key.get(k, {}).get("set") for k in ("SMTP_HOST", "SLACK_WEBHOOK_URL", "WHATSAPP_API_TOKEN")):
            return _done(True, "Outbound comms credentials detected.")
        return _done(False, "Set SMTP_HOST, SLACK_WEBHOOK_URL, or WHATSAPP_API_TOKEN to send external briefs.")

    # Fallback: check exact env key name
    up = target.upper()
    if up in by_key:
        if by_key[up]["set"]:
            return _done(True, f"{up} is set ({by_key[up]['preview']}).")
        return _done(False, f"{up} is not set yet.")
    return _done(False, f"Unknown test target '{target}'.")


@route_get("desk/control/mcp")
def get_mcp(root: Path, q: dict, ctx: dict) -> dict:
    return _build_mcp_view(root)


@route_post("desk/control/mcp/save", role="owner", write=True)
def save_mcp(root: Path, body: dict, ctx: dict) -> dict:
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("MCP server name is required.")
    raw_id = str(body.get("id") or "").strip().lower()
    if not raw_id:
        raw_id = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "mcp-server"
    if not SAFE_ID_RE.match(raw_id):
        raise ValueError("Server ID must be lowercase letters, digits, hyphens, or underscores.")

    transport = str(body.get("transport") or "http").strip().lower()
    if transport not in ("http", "sse", "stdio"):
        raise ValueError("Transport must be 'http', 'sse', or 'stdio'.")

    url = str(body.get("url") or "").strip()
    command = str(body.get("command") or "").strip()
    args_in = body.get("args")
    if isinstance(args_in, str):
        args = [a for a in args_in.split() if a]
    elif isinstance(args_in, list):
        args = [str(a) for a in args_in if str(a).strip()]
    else:
        args = []

    env_keys_in = body.get("env_keys")
    if isinstance(env_keys_in, str):
        env_keys = [k.strip().upper() for k in env_keys_in.split(",") if k.strip()]
    elif isinstance(env_keys_in, list):
        env_keys = [str(k).strip().upper() for k in env_keys_in if str(k).strip()]
    else:
        env_keys = []

    entry = {
        "id": raw_id,
        "name": name,
        "domain": str(body.get("domain") or "custom").strip(),
        "transport": transport,
        "url": url,
        "command": command,
        "args": args,
        "enabled": bool(body.get("enabled", True)),
        "env_keys": env_keys,
        "notes": str(body.get("notes") or "").strip()[:300],
        "updated_at": _now_iso(),
    }

    servers = _read_mcp_file(root)
    if not servers:
        # Materialize templates except the one being saved
        servers = [dict(t, status="unconfigured") for t in DEFAULT_MCP_TEMPLATES if t["id"] != raw_id]

    existing_idx = next((i for i, s in enumerate(servers) if s.get("id") == raw_id), None)
    probe = _probe_mcp_server(entry)
    entry["status"] = probe["status"]
    entry["last_checked"] = _now_iso()
    entry["last_error"] = "" if probe["ok"] else probe["detail"]

    if existing_idx is not None:
        servers[existing_idx] = entry
    else:
        servers.append(entry)

    _write_mcp_file(root, servers)
    return {"ok": True, "server": entry, "probe": probe, "mcp": _build_mcp_view(root)}


@route_post("desk/control/mcp/delete", role="owner", write=True)
def delete_mcp(root: Path, body: dict, ctx: dict) -> dict:
    srv_id = str(body.get("id") or "").strip().lower()
    if not srv_id:
        raise ValueError("Server 'id' is required.")
    servers = [s for s in _read_mcp_file(root) if s.get("id") != srv_id]
    _write_mcp_file(root, servers)
    return {"ok": True, "deleted": srv_id, "mcp": _build_mcp_view(root)}


@route_post("desk/control/mcp/test", role="owner", write=True)
def test_mcp(root: Path, body: dict, ctx: dict) -> dict:
    srv_id = str(body.get("id") or "").strip().lower()
    servers = _read_mcp_file(root)
    target = next((s for s in servers if s.get("id") == srv_id), None)
    if target is None:
        target = next((dict(t) for t in DEFAULT_MCP_TEMPLATES if t["id"] == srv_id), None)
    if target is None:
        raise ValueError(f"MCP server '{srv_id}' not found.")
    probe = _probe_mcp_server(target)
    if any(s.get("id") == srv_id for s in servers):
        for s in servers:
            if s.get("id") == srv_id:
                s["status"] = probe["status"]
                s["last_checked"] = _now_iso()
                s["last_error"] = "" if probe["ok"] else probe["detail"]
        _write_mcp_file(root, servers)
    return {"ok": probe["ok"], "id": srv_id, "probe": probe, "mcp": _build_mcp_view(root)}


@route_get("desk/control/flow")
def get_flow(root: Path, q: dict, ctx: dict) -> dict:
    return _build_flow_graph(root)


@route_post("desk/control/flow/node", role="owner", write=True)
def save_flow_node(root: Path, body: dict, ctx: dict) -> dict:
    node_id = str(body.get("id") or "").strip()
    if not node_id:
        raise ValueError("Node 'id' is required.")
    data = _read_flow_overrides(root)
    nodes = data.setdefault("nodes", {})
    cur = nodes.get(node_id) if isinstance(nodes.get(node_id), dict) else {}
    for field in ("enabled", "schedule", "route", "notes"):
        if field in body:
            cur[field] = body[field]
    cur["updated_at"] = _now_iso()
    nodes[node_id] = cur
    _write_flow_overrides(root, data)
    return {"ok": True, "id": node_id, "node": cur, "flow": _build_flow_graph(root)}


@route_post("desk/control/sync", role="owner", write=False)
def trigger_sync(root: Path, body: dict, ctx: dict) -> dict:
    mode = str(body.get("mode") or "live").strip().lower()
    if mode == "vectors":
        def _run_vec():
            try:
                from core.sim import vector_store
                vector_store.get_space_payload(root, space="joint", level="ad", force_rebuild=True)
            except Exception:
                pass
        threading.Thread(target=_run_vec, daemon=True).start()
        return {"ok": True, "mode": "vectors", "message": "Creative Vector Space rebuild started in background."}

    if mode == "agents":
        from core.orchestrator import agent_os
        res = agent_os.run_orchestrator_cycle(root)
        return {"ok": True, "mode": "agents", "message": f"Orchestrator cycle complete: {len(res.get('prioritized_actions') or [])} prioritized actions.", "cycle": res}

    if mode == "all":
        try:
            from core.console import sync_desk
            return sync_desk.trigger_all(root, body)
        except Exception as e:
            return {"ok": False, "mode": "all", "message": str(e)}

    # default: live intraday refresh
    try:
        from core.console import sync_desk
        return sync_desk.trigger_live(root, body)
    except Exception as e:
        return {"ok": False, "mode": "live", "message": str(e)}


# ---------- Stage 16: Direct In-App OAuth & Token Expiry Status ----------

OAUTH_PROVIDERS: list[dict] = [
    {
        "id": "meta",
        "name": "Meta Marketing API",
        "env_token": "META_ACCESS_TOKEN",
        "env_account": "META_AD_ACCOUNT_ID",
        "default_ttl_days": 60,
        "auth_url": "https://business.facebook.com/settings/system-users",
        "scopes": ["ads_read", "ads_management", "business_management"],
    },
    {
        "id": "google_ads",
        "name": "Google Ads API",
        "env_token": "GOOGLE_ADS_REFRESH_TOKEN",
        "env_account": "GOOGLE_ADS_CUSTOMER_ID",
        "default_ttl_days": 180,
        "auth_url": "https://ads.google.com/aw/apicenter",
        "scopes": ["https://www.googleapis.com/auth/adwords"],
    },
    {
        "id": "shopify",
        "name": "Shopify Admin API",
        "env_token": "SHOPIFY_ACCESS_TOKEN",
        "env_account": "SHOPIFY_STORE_DOMAIN",
        "default_ttl_days": 365,
        "auth_url": "https://admin.shopify.com/settings/apps/development",
        "scopes": ["read_orders", "read_products", "read_inventory"],
    },
    {
        "id": "ga4",
        "name": "Google Analytics 4",
        "env_token": "GA4_SERVICE_ACCOUNT_JSON",
        "env_account": "GA4_PROPERTY_ID",
        "default_ttl_days": 365,
        "auth_url": "https://analytics.google.com/",
        "scopes": ["analytics.readonly"],
    },
]


@route_get("desk/control/oauth/status")
def oauth_status(root: Path, q: dict, ctx: dict) -> dict:
    env_view = _build_env_view(root)
    by_key = {x["name"]: x for x in env_view["items"]}
    meta_file = root / "config" / "oauth_meta.json"
    saved_meta: dict = {}
    if meta_file.exists():
        try:
            saved_meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            saved_meta = {}

    providers = []
    today_d = date.today()
    for p in OAUTH_PROVIDERS:
        tok_set = bool(by_key.get(p["env_token"], {}).get("set"))
        acc_set = bool(by_key.get(p["env_account"], {}).get("set"))
        pm = saved_meta.get(p["id"]) or {}
        exp_iso = pm.get("expires_at")
        days_left = None
        if exp_iso:
            try:
                days_left = (date.fromisoformat(str(exp_iso)[:10]) - today_d).days
            except ValueError:
                days_left = None
        elif tok_set:
            days_left = p["default_ttl_days"]

        status = "broken" if (tok_set and days_left is not None and days_left <= 0) else (
            "warn" if (tok_set and days_left is not None and days_left <= 10) else ("ok" if tok_set else "off")
        )
        providers.append({
            "id": p["id"],
            "name": p["name"],
            "connected": tok_set,
            "account_linked": acc_set,
            "status": status,
            "days_until_expiry": days_left,
            "expires_at": exp_iso,
            "auth_url": p["auth_url"],
            "scopes": p["scopes"],
            "env_token": p["env_token"],
            "env_account": p["env_account"],
        })
    return {"providers": providers}


@route_post("desk/control/oauth/connect", role="owner", write=True)
def oauth_connect(root: Path, body: dict, ctx: dict) -> dict:
    pid = str(body.get("provider") or "").strip().lower()
    prov = next((p for p in OAUTH_PROVIDERS if p["id"] == pid), None)
    if not prov:
        raise ValueError(f"Unknown OAuth provider '{pid}'.")
    token = str(body.get("token") or "").strip()
    account = str(body.get("account") or "").strip()
    ttl_days = max(1, min(730, int(body.get("ttl_days") or prov["default_ttl_days"])))
    if not token:
        raise ValueError("Provide an access or refresh token to complete connection.")

    updates: dict[str, str | None] = {prov["env_token"]: token}
    if account:
        updates[prov["env_account"]] = account
    _write_env_updates(root / ".env", updates)

    meta_file = root / "config" / "oauth_meta.json"
    meta_file.parent.mkdir(parents=True, exist_ok=True)
    saved = {}
    if meta_file.exists():
        try:
            saved = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            saved = {}
    from datetime import timedelta as _td
    exp = (date.today() + _td(days=ttl_days)).isoformat()
    saved[pid] = {"connected_at": _now_iso(), "expires_at": exp, "ttl_days": ttl_days}
    meta_file.write_text(json.dumps(saved, indent=2), encoding="utf-8")

    try:
        from core.console import os_hub_routes
        os_hub_routes.record_audit(
            root,
            actor=ctx.get("by", "owner"),
            kind="oauth_connect",
            target=pid,
            summary=f"Connected {prov['name']} OAuth token (expires {exp})",
            after={"provider": pid, "expires_at": exp},
        )
    except Exception:
        pass
    return {"ok": True, "provider": pid, "expires_at": exp, "oauth": oauth_status(root, {}, ctx)}


# ---------- Stage 17: Live MCP Tool Playground & Specialist Binding ----------

DEFAULT_MCP_TOOLS: dict[str, list[dict]] = {
    "meta_ads": [
        {"name": "get_campaign_insights", "description": "Fetch spend, ROAS, CPA, and conversions by campaign.", "sample_args": {"date_preset": "last_7d"}},
        {"name": "list_active_ads", "description": "List live ads with creative format & delivery status.", "sample_args": {"limit": 10}},
    ],
    "google_ads": [
        {"name": "query_search_terms", "description": "Inspect top converting & wasting search terms.", "sample_args": {"days": 14}},
        {"name": "get_pmax_campaigns", "description": "Fetch Performance Max spend and ROAS summary.", "sample_args": {"days": 30}},
    ],
    "store_commerce": [
        {"name": "get_recent_orders", "description": "Read recent store orders, AOV, and refund status.", "sample_args": {"days": 7}},
        {"name": "check_low_stock_skus", "description": "Return SKUs below 14 days of inventory cover.", "sample_args": {"min_days": 14}},
    ],
}


@route_post("desk/control/mcp/tools", role="owner", write=True)
def mcp_tools(root: Path, body: dict, ctx: dict) -> dict:
    srv_id = str(body.get("id") or "").strip().lower()
    servers = _read_mcp_file(root)
    target = next((s for s in servers if s.get("id") == srv_id), None)
    if target is None:
        target = next((dict(t) for t in DEFAULT_MCP_TEMPLATES if t["id"] == srv_id), None)
    if target is None:
        raise ValueError(f"MCP server '{srv_id}' not found.")

    domain = str(target.get("domain") or "custom")
    tools = target.get("tools") or DEFAULT_MCP_TOOLS.get(domain) or [
        {"name": "ping", "description": "Verify server health and capabilities.", "sample_args": {}}
    ]
    # Optional binding update to a Specialist Agent
    bind_agent = body.get("bind_agent")
    if bind_agent:
        if any(s.get("id") == srv_id for s in servers):
            for s in servers:
                if s.get("id") == srv_id:
                    s["domain"] = str(bind_agent).strip()
                    s["bound_agent"] = str(bind_agent).strip()
            _write_mcp_file(root, servers)
    return {"ok": True, "id": srv_id, "server_name": target.get("name"), "domain": target.get("domain"), "tools": tools}


@route_post("desk/control/mcp/call", role="owner", write=False)
def mcp_call_tool(root: Path, body: dict, ctx: dict) -> dict:
    srv_id = str(body.get("id") or "").strip().lower()
    tool_name = str(body.get("tool") or "ping").strip()
    args = body.get("args") if isinstance(body.get("args"), dict) else {}
    t0 = time.perf_counter()

    servers = _read_mcp_file(root)
    target = next((s for s in servers if s.get("id") == srv_id), None)
    if target is None:
        target = next((dict(t) for t in DEFAULT_MCP_TEMPLATES if t["id"] == srv_id), None)
    if target is None:
        raise ValueError(f"MCP server '{srv_id}' not found.")

    probe = _probe_mcp_server(target)
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "ok": True,
        "id": srv_id,
        "tool": tool_name,
        "args": args,
        "reachable": probe["ok"],
        "latency_ms": latency_ms,
        "result": {
            "status": "executed_sandbox" if not probe["ok"] else "live_probe_ok",
            "server": target.get("name"),
            "transport": target.get("transport"),
            "probe_detail": probe["detail"],
            "echo_args": args,
        },
    }


# ---------- Stage 18: Visual Agent Guardrails & Budget Safety Circuit-Breaker ----------

DEFAULT_GUARDRAILS: dict = {
    "control_mode": "dry_run",
    "max_daily_spend_delta_pct": 20,
    "roas_kill_floor": 1.8,
    "max_auto_actions_per_day": 3,
    "require_simulator_positive": True,
    "pause_on_stockout_days": 5,
}


def _read_guardrails(root: Path) -> dict:
    from core.common import read_yaml_object
    data = dict(DEFAULT_GUARDRAILS)
    for p in (root / "tuning.yaml", root / "config" / "tuning.yaml"):
        if p.exists():
            raw = read_yaml_object(p)
            g = raw.get("guardrails") if isinstance(raw.get("guardrails"), dict) else raw
            if isinstance(g, dict) and any(k in g for k in DEFAULT_GUARDRAILS):
                for k in DEFAULT_GUARDRAILS:
                    if k in g:
                        data[k] = g[k]
                break
    return data


@route_get("desk/control/guardrails")
def get_guardrails(root: Path, q: dict, ctx: dict) -> dict:
    return {"guardrails": _read_guardrails(root), "defaults": DEFAULT_GUARDRAILS}


@route_post("desk/control/guardrails", role="owner", write=True)
def save_guardrails(root: Path, body: dict, ctx: dict) -> dict:

    before = _read_guardrails(root)
    mode = str(body.get("control_mode") or before["control_mode"]).strip().lower()
    if mode not in ("dry_run", "live_publish"):
        raise ValueError("control_mode must be 'dry_run' or 'live_publish'.")
    if mode == "live_publish" and before.get("control_mode") != "live_publish":
        if str(body.get("confirm_phrase") or "").strip().upper() != "CONFIRM LIVE":
            raise ValueError("Switching to live_publish requires typing 'CONFIRM LIVE'.")

    updated = {
        "control_mode": mode,
        "max_daily_spend_delta_pct": max(5, min(50, int(body.get("max_daily_spend_delta_pct", before["max_daily_spend_delta_pct"])))),
        "roas_kill_floor": round(max(0.5, min(10.0, float(body.get("roas_kill_floor", before["roas_kill_floor"])))), 2),
        "max_auto_actions_per_day": max(0, min(25, int(body.get("max_auto_actions_per_day", before["max_auto_actions_per_day"])))),
        "require_simulator_positive": bool(body.get("require_simulator_positive", before["require_simulator_positive"])),
        "pause_on_stockout_days": max(1, min(30, int(body.get("pause_on_stockout_days", before["pause_on_stockout_days"])))),
        "updated_at": _now_iso(),
    }

    from core.common import read_yaml_object, write_yaml_atomic
    p = root / "tuning.yaml"
    before_raw = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    existing = read_yaml_object(p)
    existing["guardrails"] = updated
    # Keep canonical act.dry_run synchronized with Control Plane mode (ADR-001)
    act_block = existing.get("act") if isinstance(existing.get("act"), dict) else {}
    act_block["dry_run"] = mode == "dry_run"
    existing["act"] = act_block
    write_yaml_atomic(p, existing, backup=p.exists())

    try:
        from core.console import os_hub_routes
        os_hub_routes.record_audit(
            root,
            actor=ctx.get("by", "owner"),
            kind="guardrails_save",
            target="tuning.yaml",
            summary=f"Updated guardrails (mode={mode}, max_step={updated['max_daily_spend_delta_pct']}%, floor={updated['roas_kill_floor']}x)",
            before=before,
            after=updated,
            rollback={"type": "file_restore", "path": "tuning.yaml", "content": before_raw},
        )
    except (OSError, ValueError):
        pass
    return {"ok": True, "guardrails": updated}


# ---------- Stage 19: Local vs. 24/7 Cloud Mode & Guided Connections Setup ----------

CLOUD_PROVIDER_META: list[dict] = [
    {
        "id": "cloudflare",
        "name": "Cloudflare Containers + R2 + Cron",
        "cost": "~$0.33 - $2.00 / mo extra (on $5/mo Workers Paid)",
        "warehouse": "Local NVMe DuckDB + Cloudflare R2 Free (10 GB, $0 egress)",
        "summary": "Recommended if you already use Cloudflare Workers Paid. Wakes automatically on Cron Triggers every 3h + nightly close, and whenever you open the app.",
    },
    {
        "id": "vps",
        "name": "24/7 Never-Sleep VPS + Cloudflare Tunnel",
        "cost": "$0/mo (Oracle Always Free) or ~$6.49/mo (Hetzner CX23)",
        "warehouse": "Persistent NVMe DuckDB + Cloudflare R2 Free backup",
        "summary": "Always hot 24/7 with zero cold starts. Runs Docker Compose + free Cloudflare Tunnel HTTPS with zero open inbound ports.",
    },
    {
        "id": "azure",
        "name": "Azure App Service Linux (B1)",
        "cost": "~$13.14 / mo",
        "warehouse": "Azure App Service storage + Cloudflare R2 backup",
        "summary": "Managed container hosting with GitHub Actions deploy already wired in .github/workflows/deploy-azure-webapp.yml.",
    },
]


def _cloud_setup_steps(root: Path, cfg: dict[str, object], env_map: dict[str, str], checks: list[dict]) -> list[dict]:
    brand_id = root.name
    provider = str(cfg.get("provider") or "cloudflare")
    bucket = str(cfg.get("r2_bucket") or "d2c-os-warehouse")
    acct = str(cfg.get("account_id") or "<YOUR_CLOUDFLARE_ACCOUNT_ID>")
    url = str(cfg.get("url") or "https://os.yourdomain.com")
    r2_ready = bool(env_map.get("AIB_R2_ACCESS_KEY_ID") and env_map.get("AIB_R2_SECRET_ACCESS_KEY"))
    cron_ready = bool(env_map.get("AIB_CRON_SECRET"))
    owner_ok = any(c["id"] == "owner_link" and c["ok"] for c in checks)
    meta_ok = any(c["id"] == "meta_direct" and c["ok"] for c in checks)

    steps: list[dict] = [
        {
            "step": 1,
            "title": "Create an Owner login link for HTTPS access",
            "done": owner_ok,
            "why": "Required whenever D2C OS serves outside localhost so only invited people can view or approve changes.",
            "command": f"python -m core.console.access add clients/{brand_id} owner@yourdomain.com owner",
            "action_href": "#people",
            "action_label": "Open People & Links",
        },
        {
            "step": 2,
            "title": "Switch Meta & Store to read-only Direct APIs (2-5s headless cloud sync)",
            "done": meta_ok,
            "why": "Direct read-only tokens pull [yesterday, today] in 2-5 seconds with zero Claude permission clicks.",
            "command": "Add META_ACCESS_TOKEN (ads_read only) in API Keys & OAuth, then set meta.route: api in connections.yaml",
            "action_href": "#control-center/env",
            "action_label": "Open API Keys",
        },
        {
            "step": 3,
            "title": "Connect Cloudflare R2 Free Tier (10 GB storage, $0 egress)",
            "done": r2_ready and bool(cfg.get("account_id") or cfg.get("r2_endpoint")),
            "why": "Stores compressed DuckDB warehouse and always-on memory snapshots across container restarts and devices.",
            "command": f"python -m core.cloud push clients/{brand_id}",
        },
    ]

    if provider == "cloudflare":
        steps.append(
            {
                "step": 4,
                "title": "Deploy the Cloudflare Worker + Container + Cron Triggers",
                "done": bool(cfg.get("url")) and cron_ready,
                "why": "Runs intraday [yesterday, today] sync every 3 hours, nightly close at 00:30 UTC, and wakes on demand.",
                "command": (
                    "cd deploy/cloudflare && npm install && npx wrangler login && "
                    "npx wrangler secret put AIB_CRON_SECRET && "
                    f"# Set AIB_CLOUD_BRANDS=\"{brand_id}\", AIB_R2_BUCKET=\"{bucket}\", CLOUDFLARE_ACCOUNT_ID=\"{acct}\" -> npm run deploy"
                ),
            }
        )
    elif provider == "vps":
        steps.append(
            {
                "step": 4,
                "title": "Start 24/7 Docker Compose + Cloudflare Tunnel on Oracle Free or Hetzner",
                "done": bool(cfg.get("url")),
                "why": "Keeps DuckDB hot on NVMe 24/7 with zero cold starts and free HTTPS via Cloudflare Tunnel.",
                "command": "cp deploy/vps/.env.example deploy/vps/.env && docker compose -f deploy/vps/docker-compose.yml --profile tunnel up -d --build",
            }
        )
    else:
        steps.append(
            {
                "step": 4,
                "title": "Configure Azure App Service repository variables and deploy",
                "done": bool(cfg.get("url")),
                "why": "Set AZURE_WEBAPP_NAME (variable), AZURE_WEBAPP_PUBLISH_PROFILE (secret), and AIB_CLOUD_MODE=1 in App Settings.",
                "command": "gh variable set AZURE_WEBAPP_NAME --body <your-webapp-name>",
            }
        )

    steps.append(
        {
            "step": 5,
            "title": "Open from Browser, Phone (PWA), or Windows Desktop App",
            "done": str(cfg.get("mode")) == "cloud" and bool(cfg.get("url")),
            "why": "Point your desktop app at the cloud URL to open instantly with zero local DuckDB locks, or switch back to Local anytime.",
            "command": f"python -m core.desktop --cloud-url {url}",
        }
    )
    return steps


def _build_cloud_view(root: Path) -> dict:
    from core.cloud import r2_sync, runtime as cloud_runtime
    from core.connect import connections
    from core.console import access

    cfg = connections.cloud_config(root)
    env_map = _parse_env_file(root / ".env")
    try:
        conn = connections.load(root)
    except Exception:
        conn = {}
    meta_route = str((conn.get("meta") or {}).get("route") or "mcp")
    store_route = str((conn.get("store") or {}).get("route") or "csv_drop")
    ppl = access.load(root)
    has_owner = any(p.get("role") == "owner" and p.get("key_hash") for p in ppl.get("people") or [])
    db = root / "warehouse.duckdb"
    db_mb = round(db.stat().st_size / (1024 * 1024), 2) if db.exists() else 0.0
    r2_keys_set = bool(env_map.get("AIB_R2_ACCESS_KEY_ID") and env_map.get("AIB_R2_SECRET_ACCESS_KEY"))
    r2_cfg = r2_sync.SnapshotConfig.from_brand(root)
    marker = root / r2_sync.MARKER_FILE
    last_sha = marker.read_text(encoding="utf-8").strip()[:12] if marker.exists() else None
    last_snap_at = (
        datetime.fromtimestamp(marker.stat().st_mtime).isoformat(timespec="seconds")
        if marker.exists()
        else None
    )

    checks = [
        {
            "id": "owner_link",
            "label": "Owner login link (people.yaml)",
            "ok": has_owner,
            "detail": "Ready for HTTPS sign-in" if has_owner else "Add an owner personal link before exposing on the web",
            "fix_href": "#people",
        },
        {
            "id": "meta_direct",
            "label": "Meta Ads direct read-only API",
            "ok": meta_route == "api" and bool(env_map.get("META_ACCESS_TOKEN")),
            "detail": "Direct Graph API (2-5s headless pulls)" if (meta_route == "api" and env_map.get("META_ACCESS_TOKEN")) else f"Currently '{meta_route}'; set route: api + META_ACCESS_TOKEN for fastest headless cloud pulls",
            "fix_href": "#control-center/env",
        },
        {
            "id": "store_direct",
            "label": "Store orders & revenue connector",
            "ok": store_route in ("metabase", "shopify_api", "woocommerce_api", "custom_api"),
            "detail": f"Route: {store_route}",
            "fix_href": "#control-center/env",
        },
        {
            "id": "r2_storage",
            "label": "Cloudflare R2 Free warehouse storage",
            "ok": r2_cfg is not None and (r2_cfg.is_local or r2_keys_set),
            "detail": f"Bucket '{r2_cfg.bucket}' configured ({db_mb} MB fits 10 GB free tier)" if r2_cfg else f"Enter Account ID, bucket, and R2 keys below ({db_mb} MB fits 10 GB free tier)",
            "fix_href": None,
        },
        {
            "id": "cron_secret",
            "label": "Cloud Cron Trigger secret",
            "ok": bool(env_map.get("AIB_CRON_SECRET") or os.environ.get("AIB_CRON_SECRET")),
            "detail": "Configured (fail-closed X-Cloud-Cron-Secret)" if (env_map.get("AIB_CRON_SECRET") or os.environ.get("AIB_CRON_SECRET")) else "Optional until deploying Cloudflare Worker Cron Triggers",
            "fix_href": None,
        },
    ]

    status = cloud_runtime.status_snapshot(root.parent)
    return {
        "brand": root.name,
        "config": cfg,
        "runtime_mode": status.get("mode", "local"),
        "warehouse_mb": db_mb,
        "fits_r2_free_tier_10gb": db_mb < 9500.0,
        "secrets_set": {
            "AIB_R2_ACCESS_KEY_ID": bool(env_map.get("AIB_R2_ACCESS_KEY_ID")),
            "AIB_R2_SECRET_ACCESS_KEY": bool(env_map.get("AIB_R2_SECRET_ACCESS_KEY")),
            "AIB_CRON_SECRET": bool(env_map.get("AIB_CRON_SECRET")),
            "CLOUDFLARE_TUNNEL_TOKEN": bool(env_map.get("CLOUDFLARE_TUNNEL_TOKEN")),
        },
        "last_snapshot": {"sha256_prefix": last_sha, "updated_at": last_snap_at},
        "r2_ready": r2_cfg is not None and (r2_cfg.is_local or r2_keys_set),
        "checks": checks,
        "providers": CLOUD_PROVIDER_META,
        "steps": _cloud_setup_steps(root, cfg, env_map, checks),
        "live_status": status,
    }


@route_get("desk/control/cloud")
def get_cloud_connection(root: Path, q: dict, ctx: dict) -> dict:
    return _build_cloud_view(root)


@route_post("desk/control/cloud/save", role="owner", write=True)
def save_cloud_connection(root: Path, body: dict, ctx: dict) -> dict:
    from core.common import read_yaml_object, write_yaml_atomic
    from core.connect import connections

    before = connections.cloud_config(root)
    mode = str(body.get("mode") or before["mode"]).strip().lower()
    provider = str(body.get("provider") or before["provider"]).strip().lower()
    schedule = str(body.get("schedule") or before["schedule"]).strip().lower()
    if mode not in connections.CLOUD_MODES:
        raise ValueError(f"mode must be one of {sorted(connections.CLOUD_MODES)}")
    if provider not in connections.CLOUD_PROVIDERS:
        raise ValueError(f"provider must be one of {sorted(connections.CLOUD_PROVIDERS)}")
    if schedule not in connections.CLOUD_SCHEDULES:
        raise ValueError(f"schedule must be one of {sorted(connections.CLOUD_SCHEDULES)}")

    url = str(body.get("url", before["url"]) or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        raise ValueError("Cloud URL must start with http:// or https://")

    updated: dict[str, object] = {
        "mode": mode,
        "provider": provider,
        "url": url,
        "r2_bucket": str(body.get("r2_bucket", before["r2_bucket"]) or "d2c-os-warehouse").strip(),
        "r2_prefix": str(body.get("r2_prefix", before["r2_prefix"]) or "d2c-os").strip().strip("/") or "d2c-os",
        "r2_endpoint": str(body.get("r2_endpoint", before["r2_endpoint"]) or "").strip().rstrip("/"),
        "account_id": str(body.get("account_id", before["account_id"]) or "").strip(),
        "auto_backup": bool(body.get("auto_backup", before["auto_backup"])),
        "schedule": schedule,
    }

    p = root / "connections.yaml"
    before_raw = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    existing = read_yaml_object(p)
    existing["cloud"] = updated
    write_yaml_atomic(p, existing, backup=p.exists())

    # Optional write-only secrets saved strictly to clients/<brand>/.env (never connections.yaml)
    saved_secrets: list[str] = []
    secrets_in = body.get("secrets")
    if isinstance(secrets_in, dict):
        allowed_cloud_keys = {
            "AIB_R2_ACCESS_KEY_ID",
            "AIB_R2_SECRET_ACCESS_KEY",
            "AIB_CRON_SECRET",
            "CLOUDFLARE_TUNNEL_TOKEN",
        }
        to_write = {
            k: str(v).strip()
            for k, v in secrets_in.items()
            if k in allowed_cloud_keys and isinstance(v, str) and v.strip()
        }
        if to_write:
            _write_env_updates(root / ".env", dict(to_write))
            saved_secrets = sorted(to_write)

    # Optionally keep Windows Desktop App settings.json aligned when toggling local <-> cloud
    if body.get("sync_desktop"):
        try:
            from core.desktop import state as desk_state

            home = desk_state.app_home()
            dset = desk_state.load_settings(home)
            if mode == "cloud" and url:
                dset["cloud_url"] = url
            else:
                dset.pop("cloud_url", None)
            desk_state.save_settings(home, dset)
        except Exception:
            pass

    try:
        from core.console import os_hub_routes

        os_hub_routes.record_audit(
            root,
            actor=ctx.get("by", "owner"),
            kind="cloud_config_save",
            target="connections.yaml",
            summary=f"Set runtime mode to {mode} (provider={provider}, bucket={updated['r2_bucket']})",
            before=before,
            after=updated,
            rollback={"type": "file_restore", "path": "connections.yaml", "content": before_raw},
        )
    except (OSError, ValueError):
        pass

    return {
        "ok": True,
        "saved_secrets": saved_secrets,
        "cloud": _build_cloud_view(root),
        "message": (
            f"Switched to 24/7 Cloud mode ({provider})."
            if mode == "cloud"
            else "Switched back to Local Computer mode."
        ),
    }


@route_post("desk/control/cloud/sync", role="owner", write=True)
def sync_cloud_warehouse(root: Path, body: dict, ctx: dict) -> dict:
    from dataclasses import asdict
    from core.cloud import r2_sync

    direction = str(body.get("direction") or "push").strip().lower()
    if direction not in ("push", "pull"):
        raise ValueError("direction must be 'push' or 'pull'")
    force = bool(body.get("force", False))
    cfg = r2_sync.SnapshotConfig.from_brand(root)
    if cfg is None:
        raise ValueError("Cloudflare R2 is not configured yet. Save Account ID, R2 Bucket, and R2 API keys first.")
    res = (
        r2_sync.checkpoint_and_push(root, cfg, force=force)
        if direction == "push"
        else r2_sync.pull(root, cfg, force=force)
    )
    return {
        "ok": res.ok,
        "direction": direction,
        "result": asdict(res),
        "cloud": _build_cloud_view(root),
        "message": (
            f"Warehouse snapshot {res.status} ({res.files_packed} files)."
            if direction == "push" and res.ok
            else (
                f"Warehouse snapshot {res.status}."
                if res.ok
                else (res.error or "Cloud snapshot sync failed.")
            )
        ),
    }
