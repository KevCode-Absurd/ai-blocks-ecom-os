"""Agency-level zero-LLM MCP account discovery, brand separation, and rate-limited dynamic import.

When an agency or media buyer signs in ONCE to Meta Ads MCP and/or Shopify MCP (at agency scope),
this module:
  1. Discovers every accessible Meta Ad Account and Shopify Store directly over Python MCP ($0 LLM).
  2. Auto-pairs ad accounts and stores by brand name / domain and checks existing brands in `clients/`.
  3. Separates selected accounts into isolated brand workspaces (`clients/<brand_id>/`) via
     `core.pack.setup.create_brand_from_ui`, wiring each brand's `connections.yaml` and `mcp_servers.yaml`
     so brand data never mixes while sharing the agency's OAuth sign-in cleanly.
  4. Runs a sequential, rate-limit-aware background import queue (`start_dynamic_import`) with
     staggered delays and automatic cooldown backoff when Meta or Shopify signals throttling.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import yaml

from core.connect import connections, mcp_client
from core.pack.agency import Agency
from core.pack.contracts import CURRENCIES
from core.pack.setup import create_brand_from_ui, slug

META_ACCOUNT_TOOLS: tuple[str, ...] = (
    "ads_get_ad_accounts",
    "ads_list_ad_accounts",
    "get_ad_accounts",
    "list_ad_accounts",
    "ads_get_accounts",
    "get_accessible_ad_accounts",
)
SHOPIFY_LIST_TOOLS: tuple[str, ...] = (
    "list-shops",
    "list_shops",
    "get-shops",
    "list_stores",
    "get-shop-info",
)
_SHOPIFY_SHOP_GQL = "{ shop { name myshopifyDomain primaryDomain { url } currencyCode } }"

_IMPORT_LOCK = threading.Lock()
_IMPORT_JOBS: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def repo_root_for(brand_root: Path | str) -> Path:
    """Resolve the repository root containing `clients/` and `agency/` from a brand or agency path."""
    p = Path(brand_root).resolve()
    if p.parent.name == "clients":
        return p.parent.parent
    if p.name == "agency":
        return p.parent
    return p.parent


def _norm_account_id(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    digits = re.sub(r"^act_", "", s, flags=re.I)
    if digits.isdigit() and 5 <= len(digits) <= 22:
        return f"act_{digits}"
    return ""


def _norm_domain(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    s = re.sub(r"^https?://", "", s).split("/", 1)[0].strip()
    return s


def _norm_currency(raw: Any) -> str:
    c = str(raw or "").strip().upper()
    return c if c in CURRENCIES else "USD"


def _name_tokens(text: str) -> set[str]:
    clean = re.sub(r"\.myshopify\.com$|\.com$|\.in$|\.co$|\.io$|\.shop$", "", str(text or "").lower())
    toks = [t for t in re.split(r"[^a-z0-9]+", clean) if len(t) >= 2 and t not in ("ads", "ad", "account", "store", "shop", "official", "india", "us", "uk", "inc", "llc", "pvt", "ltd", "d2c", "brand", "meta", "facebook")]
    return set(toks)


def _existing_brand_maps(repo: Path) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """Map existing `act_...` account IDs and store domains to their brand IDs in `clients/`."""
    by_acct: dict[str, str] = {}
    by_domain: dict[str, str] = {}
    all_ids: set[str] = set()
    clients_dir = repo / "clients"
    if not clients_dir.is_dir():
        return by_acct, by_domain, all_ids
    for child in sorted(clients_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        bid = child.name
        all_ids.add(bid)
        try:
            conn = connections.load(child)
        except Exception:
            continue
        acct = _norm_account_id((conn.get("meta") or {}).get("account_id"))
        if acct:
            by_acct[acct] = bid
        dom = _norm_domain((conn.get("store") or {}).get("domain"))
        if dom:
            by_domain[dom] = bid
    return by_acct, by_domain, all_ids


def _extract_meta_accounts(payload: Any) -> list[dict[str, Any]]:
    """Recursively extract ad account records from any Meta MCP response shape."""
    found: dict[str, dict[str, Any]] = {}

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        acct_id = _norm_account_id(node.get("account_id") or node.get("ad_account_id") or node.get("id"))
        if acct_id and any(k in node for k in ("name", "currency", "account_status", "business_name", "account_id", "ad_account_id")):
            biz = node.get("business")
            biz_name = str(node.get("business_name") or (biz.get("name") if isinstance(biz, dict) else "") or "").strip()
            status_raw = node.get("account_status") or node.get("status") or ""
            status_str = "ACTIVE" if str(status_raw) in ("1", "ACTIVE", "active") else str(status_raw or "ACTIVE")
            found[acct_id] = {
                "account_id": acct_id,
                "name": str(node.get("name") or acct_id).strip()[:100],
                "currency": _norm_currency(node.get("currency")),
                "business_name": biz_name[:100],
                "status": status_str[:30],
            }
        for val in node.values():
            if isinstance(val, (dict, list)):
                walk(val)

    walk(payload)
    return list(found.values())


def _extract_shopify_stores(payload: Any) -> list[dict[str, Any]]:
    """Recursively extract Shopify store records from MCP `get-shop-info`, `list-shops`, or GraphQL responses."""
    found: dict[str, dict[str, Any]] = {}

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        dom = _norm_domain(
            node.get("myshopifyDomain")
            or node.get("myshopify_domain")
            or node.get("domain")
            or node.get("shop_domain")
            or node.get("shop")
        )
        if not dom and isinstance(node.get("primaryDomain"), dict):
            dom = _norm_domain(node["primaryDomain"].get("url"))
        if dom and ("." in dom):
            url = str(
                (node.get("primaryDomain") or {}).get("url")
                if isinstance(node.get("primaryDomain"), dict)
                else (node.get("url") or f"https://{dom}")
            ).strip()
            found[dom] = {
                "domain": dom,
                "name": str(node.get("name") or dom.split(".")[0].replace("-", " ").title()).strip()[:100],
                "currency": _norm_currency(node.get("currencyCode") or node.get("currency")),
                "url": url,
            }
        for val in node.values():
            if isinstance(val, (dict, list)):
                walk(val)

    walk(payload)
    return list(found.values())


def _discover_meta(
    root: Path,
    *,
    tools_fn: Callable[[Path, str], dict[str, Any]] | None = None,
    call_fn: Callable[[Path, str, str, dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    if not mcp_client.is_ready(root, "meta"):
        return [], "Meta Ads MCP is not signed in yet."
    t_res = (tools_fn or (lambda r, s: mcp_client.list_tools(r, s)))(root, "meta")
    available = set(t_res.get("tools") or []) if isinstance(t_res, dict) and t_res.get("ok") else set()
    candidates = [t for t in META_ACCOUNT_TOOLS if t in available] if available else list(META_ACCOUNT_TOOLS[:2])
    if not candidates and available:
        candidates = [t for t in sorted(available) if "account" in t.lower() and ("get" in t.lower() or "list" in t.lower())]
    if not candidates:
        return [], "Connected Meta Ads MCP did not expose an ad-accounts listing tool."

    runner = call_fn or (lambda r, s, t, a: mcp_client.call_tool(r, s, t, a, timeout=45.0, allow_writes=False))
    last_err: str | None = None
    for tool_name in candidates:
        res = runner(root, "meta", tool_name, {})
        if res.get("ok"):
            accounts = _extract_meta_accounts(res.get("response"))
            if accounts:
                return accounts, None
        else:
            last_err = str(res.get("error") or f"{tool_name} failed")
    return [], last_err


def _discover_shopify(
    root: Path,
    *,
    tools_fn: Callable[[Path, str], dict[str, Any]] | None = None,
    call_fn: Callable[[Path, str, str, dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    if not mcp_client.is_ready(root, "shopify"):
        return [], "Shopify MCP is not signed in yet."
    t_res = (tools_fn or (lambda r, s: mcp_client.list_tools(r, s)))(root, "shopify")
    available = set(t_res.get("tools") or []) if isinstance(t_res, dict) and t_res.get("ok") else set()
    candidates = [t for t in SHOPIFY_LIST_TOOLS if t in available] if available else ["list-shops", "get-shop-info"]
    runner = call_fn or (lambda r, s, t, a: mcp_client.call_tool(r, s, t, a, timeout=45.0, allow_writes=False))

    stores: dict[str, dict[str, Any]] = {}
    last_err: str | None = None
    for tool_name in candidates:
        res = runner(root, "shopify", tool_name, {})
        if res.get("ok"):
            for st in _extract_shopify_stores(res.get("response")):
                stores[st["domain"]] = st
            if stores and tool_name != "get-shop-info":
                break
        else:
            last_err = str(res.get("error") or f"{tool_name} failed")

    if not stores and (not available or "graphql_query" in available):
        res = runner(root, "shopify", "graphql_query", {"query": _SHOPIFY_SHOP_GQL})
        if res.get("ok"):
            for st in _extract_shopify_stores(res.get("response")):
                stores[st["domain"]] = st
        elif not last_err:
            last_err = str(res.get("error") or "Shopify graphql_query failed")

    return list(stores.values()), (None if stores else last_err)


def _pair_score(acct: dict[str, Any], store: dict[str, Any]) -> int:
    t_acct = _name_tokens(acct.get("name", "")) | _name_tokens(acct.get("business_name", ""))
    t_store = _name_tokens(store.get("name", "")) | _name_tokens(store.get("domain", ""))
    if not t_acct or not t_store:
        return 0
    overlap = t_acct & t_store
    if not overlap:
        return 0
    score = len(overlap) * 10
    if acct.get("currency") == store.get("currency"):
        score += 3
    return score


def _unique_slug(base_name: str, used: set[str], fallback_suffix: str = "") -> str:
    cand = slug(base_name) or slug(fallback_suffix) or "brand"
    if len(cand) < 2:
        cand = "brand-01"
    if cand not in used:
        used.add(cand)
        return cand
    for idx in range(2, 100):
        alt = f"{cand[:36]}-{idx}"
        if alt not in used:
            used.add(alt)
            return alt
    return f"{cand[:32]}-{int(time.time()) % 10000}"


def discover_accounts(
    root: Path | str,
    *,
    tools_fn: Callable[[Path, str], dict[str, Any]] | None = None,
    call_fn: Callable[[Path, str, str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Discover all accessible Meta ad accounts and Shopify stores via zero-LLM MCP and suggest isolated brands."""
    root_p = Path(root).resolve()
    repo = repo_root_for(root_p)
    by_acct, by_domain, existing_ids = _existing_brand_maps(repo)

    meta_accounts, meta_err = _discover_meta(root_p, tools_fn=tools_fn, call_fn=call_fn)
    shopify_stores, shopify_err = _discover_shopify(root_p, tools_fn=tools_fn, call_fn=call_fn)

    for a in meta_accounts:
        a["existing_brand_id"] = by_acct.get(a["account_id"])
    for s in shopify_stores:
        s["existing_brand_id"] = by_domain.get(s["domain"])

    # Auto-pair Meta ad accounts and Shopify stores by existing brand mapping or name/domain match
    used_stores: set[str] = set()
    used_slugs: set[str] = set(existing_ids)
    suggestions: list[dict[str, Any]] = []

    for acct in meta_accounts:
        matched_store: dict[str, Any] | None = None
        if acct.get("existing_brand_id"):
            for st in shopify_stores:
                if st["domain"] not in used_stores and st.get("existing_brand_id") == acct["existing_brand_id"]:
                    matched_store = st
                    break
        if matched_store is None:
            best_score = 0
            for st in shopify_stores:
                if st["domain"] in used_stores:
                    continue
                sc = _pair_score(acct, st)
                if sc > best_score:
                    best_score = sc
                    matched_store = st
        if matched_store is not None:
            used_stores.add(matched_store["domain"])

        existing_id = acct.get("existing_brand_id") or (matched_store.get("existing_brand_id") if matched_store else None)
        brand_name = str(acct.get("name") or (matched_store.get("name") if matched_store else "") or acct["account_id"]).strip()
        brand_id = str(existing_id) if existing_id else _unique_slug(brand_name, used_slugs, acct["account_id"])
        currency = _norm_currency(acct.get("currency") or (matched_store.get("currency") if matched_store else "USD"))
        suggestions.append(
            {
                "brand_id": brand_id,
                "brand_name": brand_name,
                "currency": currency,
                "market": "india_prepaid" if currency == "INR" else "global_prepaid",
                "meta_account_id": acct["account_id"],
                "meta_account_name": acct["name"],
                "meta_status": acct.get("status") or "ACTIVE",
                "shopify_domain": matched_store["domain"] if matched_store else "",
                "shopify_name": matched_store["name"] if matched_store else "",
                "store_platform": "shopify" if matched_store else "shopify",
                "already_exists": bool(existing_id),
                "existing_brand_id": existing_id,
            }
        )

    for st in shopify_stores:
        if st["domain"] in used_stores:
            continue
        existing_id = st.get("existing_brand_id")
        brand_name = str(st.get("name") or st["domain"]).strip()
        brand_id = str(existing_id) if existing_id else _unique_slug(brand_name, used_slugs, st["domain"])
        currency = _norm_currency(st.get("currency") or "USD")
        suggestions.append(
            {
                "brand_id": brand_id,
                "brand_name": brand_name,
                "currency": currency,
                "market": "india_prepaid" if currency == "INR" else "global_prepaid",
                "meta_account_id": "",
                "meta_account_name": "",
                "meta_status": "",
                "shopify_domain": st["domain"],
                "shopify_name": st["name"],
                "store_platform": "shopify",
                "already_exists": bool(existing_id),
                "existing_brand_id": existing_id,
            }
        )

    return {
        "ok": bool(meta_accounts or shopify_stores),
        "meta_accounts": meta_accounts,
        "shopify_stores": shopify_stores,
        "suggestions": suggestions,
        "errors": {k: v for k, v in (("meta", meta_err), ("shopify", shopify_err)) if v},
        "rate_limits": {
            "meta": mcp_client.rate_limit_snapshot("meta"),
            "shopify": mcp_client.rate_limit_snapshot("shopify"),
        },
    }


def _update_brand_connections(ws: Path, *, meta_account_id: str, shopify_domain: str, by: str) -> None:
    """Wire a brand's `connections.yaml` and `mcp_servers.yaml` for zero-LLM direct MCP."""
    conn_p = ws / "connections.yaml"
    data = yaml.safe_load(conn_p.read_text(encoding="utf-8")) if conn_p.is_file() else {}
    if not isinstance(data, dict):
        data = {}
    meta = dict(data.get("meta") or {})
    meta["route"] = "mcp"
    if meta_account_id:
        meta["account_id"] = meta_account_id
    data["meta"] = meta

    store = dict(data.get("store") or {})
    if shopify_domain:
        store["domain"] = shopify_domain
        store["platform"] = "shopify"
        if store.get("route") in (None, "", "csv_drop"):
            store["route"] = "shopify_api"
    data["store"] = store
    conn_p.write_text(
        "# How this brand's data gets in. Keys go in .env in this folder, never here.\n"
        + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    mcp_client.set_mode(ws, "direct", by=by)


def provision_brands(
    root: Path | str,
    brands: list[dict[str, Any]],
    *,
    start_import: bool = True,
    stagger_seconds: float = 3.0,
    by: str = "owner",
    sync_runner: Callable[[Path], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create or update isolated brand workspaces from discovered agency accounts, then optionally start safe import."""
    if not isinstance(brands, list) or not brands:
        raise ValueError("Select at least one brand account to set up.")
    root_p = Path(root).resolve()
    repo = repo_root_for(root_p)
    ag = Agency(repo)
    prev_active = ag.active()

    created: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    ready_ids: list[str] = []

    for item in brands:
        if not isinstance(item, dict):
            continue
        bname = str(item.get("brand_name") or item.get("meta_account_name") or item.get("shopify_name") or "").strip()
        acct = _norm_account_id(item.get("meta_account_id"))
        dom = _norm_domain(item.get("shopify_domain"))
        bid = str(item.get("existing_brand_id") or item.get("brand_id") or "").strip().lower() or slug(bname)
        if not bname:
            bname = bid or acct or dom
        if not bid or len(bid) < 2:
            errors.append({"brand_name": bname, "error": "Could not derive a valid brand id."})
            continue
        ws = repo / "clients" / bid
        try:
            if ws.is_dir():
                _update_brand_connections(ws, meta_account_id=acct, shopify_domain=dom, by=by)
                updated.append({"brand_id": bid, "brand_name": bname, "meta_account_id": acct, "shopify_domain": dom})
                ready_ids.append(bid)
            else:
                currency = _norm_currency(item.get("currency") or "USD")
                market = str(item.get("market") or ("india_prepaid" if currency == "INR" else "global_prepaid"))
                create_brand_from_ui(
                    repo,
                    {
                        "brand_name": bname,
                        "brand_id": bid,
                        "currency": currency,
                        "market": market,
                        "store_platform": str(item.get("store_platform") or "shopify"),
                        "meta_route": "mcp",
                        "meta_account_id": acct,
                        "store_route": "shopify_api" if dom else "csv_drop",
                        "store_domain": dom,
                        "website": f"https://{dom}" if dom else "",
                    },
                )
                _update_brand_connections(ws, meta_account_id=acct, shopify_domain=dom, by=by)
                created.append({"brand_id": bid, "brand_name": bname, "meta_account_id": acct, "shopify_domain": dom})
                ready_ids.append(bid)
        except Exception as exc:
            errors.append({"brand_id": bid, "brand_name": bname, "error": str(exc)[:240]})

    # Keep previous active brand if it still exists
    if prev_active and (repo / "clients" / prev_active).is_dir() and prev_active in ag.ids():
        try:
            ag.switch(prev_active)
        except Exception:
            pass

    import_job: dict[str, Any] | None = None
    if start_import and ready_ids:
        import_job = start_dynamic_import(
            repo,
            ready_ids,
            stagger_seconds=stagger_seconds,
            sync_runner=sync_runner,
        )

    return {
        "ok": bool(created or updated),
        "created": created,
        "updated": updated,
        "errors": errors,
        "brands_ready": ready_ids,
        "import_job": import_job,
    }


def _default_brand_sync(brand_root: Path) -> dict[str, Any]:
    from core.alwayson import autosync

    res = autosync.run(brand_root, "pull")
    ms = res.get("meta_store") if isinstance(res, dict) else {}
    state = str((ms or {}).get("state") or "done")
    msg = str((ms or {}).get("message") or "Synced")
    ok = state in ("done", "busy")
    return {"ok": ok, "message": msg, "seconds": res.get("seconds") if isinstance(res, dict) else None}


def start_dynamic_import(
    repo: Path | str,
    brand_ids: list[str],
    *,
    stagger_seconds: float = 3.0,
    sync_runner: Callable[[Path], dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run a sequential, rate-limit-aware background import queue across multiple isolated brands."""
    repo_p = Path(repo).resolve()
    key = str(repo_p)
    clean_ids = [str(b).strip().lower() for b in brand_ids if str(b).strip()]
    if not clean_ids:
        raise ValueError("Provide at least one brand_id to import.")

    cancel_ev = threading.Event()
    job_id = f"IMP-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    items = [
        {
            "brand_id": bid,
            "state": "queued",
            "started_at": None,
            "finished_at": None,
            "seconds": None,
            "message": "Waiting in queue (rate-limit safe)",
        }
        for bid in clean_ids
    ]
    job_state: dict[str, Any] = {
        "job_id": job_id,
        "state": "running",
        "started_at": _now_iso(),
        "finished_at": None,
        "stagger_seconds": float(max(0.0, stagger_seconds)),
        "total": len(items),
        "completed": 0,
        "failed": 0,
        "rate_limit_pauses": 0,
        "items": items,
        "_cancel": cancel_ev,
    }
    with _IMPORT_LOCK:
        prev = _IMPORT_JOBS.get(key)
        if prev and isinstance(prev.get("_cancel"), threading.Event):
            prev["_cancel"].set()
        _IMPORT_JOBS[key] = job_state

    run_one = sync_runner or _default_brand_sync

    def _worker() -> None:
        try:
            for idx, entry in enumerate(items):
                if cancel_ev.is_set():
                    entry["state"] = "cancelled"
                    entry["message"] = "Cancelled"
                    continue
                bid = entry["brand_id"]
                b_root = repo_p / "clients" / bid
                if not b_root.is_dir():
                    entry["state"] = "error"
                    entry["message"] = f"Brand folder clients/{bid}/ not found"
                    with _IMPORT_LOCK:
                        job_state["failed"] += 1
                    continue

                # Respect any active provider cooldown before starting next brand
                for srv in ("meta", "shopify"):
                    cd = float(mcp_client.rate_limit_snapshot(srv).get("cooldown_seconds") or 0.0)
                    if cd > 0 and not cancel_ev.is_set():
                        entry["state"] = "rate_limited"
                        entry["message"] = f"Pausing {cd:.0f}s to respect {srv} rate limits"
                        with _IMPORT_LOCK:
                            job_state["rate_limit_pauses"] += 1
                        sleep_fn(min(cd, 30.0))

                if cancel_ev.is_set():
                    entry["state"] = "cancelled"
                    entry["message"] = "Cancelled"
                    continue

                t0 = time.monotonic()
                entry["state"] = "syncing"
                entry["started_at"] = _now_iso()
                entry["message"] = "Importing data via direct MCP..."
                try:
                    res = run_one(b_root)
                    ok = bool(res.get("ok"))
                    msg = str(res.get("message") or ("Imported" if ok else "Import failed"))[:240]
                    entry["seconds"] = round(time.monotonic() - t0, 2)
                    entry["finished_at"] = _now_iso()
                    entry["state"] = "done" if ok else "error"
                    entry["message"] = msg
                    with _IMPORT_LOCK:
                        if ok:
                            job_state["completed"] += 1
                        else:
                            job_state["failed"] += 1
                    if mcp_client.is_rate_limit_error(msg):
                        with _IMPORT_LOCK:
                            job_state["rate_limit_pauses"] += 1
                        if idx < len(items) - 1 and not cancel_ev.is_set():
                            sleep_fn(min(max(stagger_seconds * 2.0, 5.0), 30.0))
                            continue
                except Exception as exc:
                    entry["seconds"] = round(time.monotonic() - t0, 2)
                    entry["finished_at"] = _now_iso()
                    entry["state"] = "error"
                    entry["message"] = f"{type(exc).__name__}: {str(exc)[:200]}"
                    with _IMPORT_LOCK:
                        job_state["failed"] += 1

                if idx < len(items) - 1 and stagger_seconds > 0 and not cancel_ev.is_set():
                    sleep_fn(stagger_seconds)
        finally:
            with _IMPORT_LOCK:
                job_state["state"] = "cancelled" if cancel_ev.is_set() else "done"
                job_state["finished_at"] = _now_iso()

    th = threading.Thread(target=_worker, daemon=True, name=f"agency-mcp-import-{job_id}")
    with _IMPORT_LOCK:
        job_state["_thread"] = th
    th.start()
    return import_status(repo_p)


def import_status(root_or_repo: Path | str) -> dict[str, Any]:
    """Return live status of the multi-brand dynamic import queue (safe JSON, no internal handles)."""
    p = Path(root_or_repo).resolve()
    repo = repo_root_for(p) if (p.parent.name == "clients" or p.name == "agency") else p
    with _IMPORT_LOCK:
        job = _IMPORT_JOBS.get(str(repo))
        if not job:
            return {"state": "idle", "total": 0, "completed": 0, "failed": 0, "items": []}
        return {
            "job_id": job["job_id"],
            "state": job["state"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "stagger_seconds": job["stagger_seconds"],
            "total": job["total"],
            "completed": job["completed"],
            "failed": job["failed"],
            "rate_limit_pauses": job["rate_limit_pauses"],
            "items": [dict(it) for it in job["items"]],
        }


def cancel_import(root_or_repo: Path | str) -> dict[str, Any]:
    """Cancel an active dynamic import queue cleanly between brands."""
    p = Path(root_or_repo).resolve()
    repo = repo_root_for(p) if (p.parent.name == "clients" or p.name == "agency") else p
    with _IMPORT_LOCK:
        job = _IMPORT_JOBS.get(str(repo))
        if job and isinstance(job.get("_cancel"), threading.Event):
            job["_cancel"].set()
            return {"ok": True, "cancelled": True, "job_id": job.get("job_id")}
    return {"ok": True, "cancelled": False}


def wait_import(root_or_repo: Path | str, timeout: float = 15.0) -> dict[str, Any]:
    """Wait for the active dynamic import thread to finish (used by tests & CLI)."""
    p = Path(root_or_repo).resolve()
    repo = repo_root_for(p) if (p.parent.name == "clients" or p.name == "agency") else p
    with _IMPORT_LOCK:
        job = _IMPORT_JOBS.get(str(repo))
        th = job.get("_thread") if isinstance(job, dict) else None
    if isinstance(th, threading.Thread):
        th.join(timeout=timeout)
    return import_status(repo)
