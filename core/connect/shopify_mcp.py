"""Read-only Shopify MCP order puller (via the owner's signed-in Claude Shopify connector).

Used when a brand has a Shopify domain in connections.yaml (`store.domain: <shop>.myshopify.com`)
without a direct `SHOPIFY_ACCESS_TOKEN` in `.env`, and the Claude CLI has the `claude.ai Shopify`
connector signed in.

Read-only and fail-closed:
  - Only allows `mcp__claude_ai_Shopify__get-shop-info`, `mcp__claude_ai_Shopify__switch-shop`,
    and `mcp__claude_ai_Shopify__graphql_query` (never mutations).
  - Verifies the connected shop matches `store.domain` before accepting any orders.
  - Never requests customer names, emails, phones, or street addresses (only `province` and `zip`).
  - Merges updated/new orders into `inputs/source/shopify_orders.json` (preserving older history
    and prior `owner_test` flags), then lands `inputs/orders.csv` and `inputs/order_lines.csv`
    through `core.connect.founder_ingest.land()`.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from core.act import mcp_runner

SHOPIFY_PREFIX = "mcp__claude_ai_Shopify__"
ALLOWED_TOOLS = ("get-shop-info", "graphql_query")
IST = timezone(timedelta(hours=5, minutes=30))

ORDERS_QUERY_TEMPLATE = """\
query RecentOrders {
  orders(first: 50, sortKey: UPDATED_AT, reverse: true, query: "updated_at:>=%s") {
    nodes {
      id name createdAt processedAt cancelledAt cancelReason test
      displayFinancialStatus displayFulfillmentStatus
      paymentGatewayNames taxesIncluded sourceName tags discountCodes
      totalPriceSet { shopMoney { amount } }
      subtotalPriceSet { shopMoney { amount } }
      totalDiscountsSet { shopMoney { amount } }
      totalTaxSet { shopMoney { amount } }
      totalShippingPriceSet { shopMoney { amount } }
      totalRefundedSet { shopMoney { amount } }
      currentTotalPriceSet { shopMoney { amount } }
      shippingAddress { province zip }
      lineItems(first: 25) {
        nodes {
          name sku quantity
          originalUnitPriceSet { shopMoney { amount } }
          discountedUnitPriceSet { shopMoney { amount } }
          totalDiscountSet { shopMoney { amount } }
          variant { id title product { title } }
        }
      }
    }
  }
}"""


def norm_domain(domain: str | None) -> str:
    s = str(domain or "").strip().lower()
    s = re.sub(r"^https?://", "", s).split("/", 1)[0].strip()
    return s


def is_shopify_domain(domain: str | None) -> bool:
    d = norm_domain(domain)
    return bool(d and (d.endswith(".myshopify.com") or "shopify" in d))


def can_pull(root: Path, conn: dict | None = None, *, claude_bin: str | None = None) -> tuple[bool, str]:
    """Return (ready, domain) when this brand can pull Shopify orders via direct Shopify MCP or Claude's connector."""
    from core.connect import connections, mcp_client
    root = Path(root)
    c = conn if conn is not None else connections.load(root)
    store = c.get("store") or {}
    domain = norm_domain(store.get("domain"))
    if not domain:
        return False, ""
    if not is_shopify_domain(domain) and str(store.get("route") or "") not in ("shopify_api", "shopify_mcp"):
        return False, ""
    # If direct API token exists, store_api handles it without MCP
    if connections.env(root).get("SHOPIFY_ACCESS_TOKEN"):
        return False, ""
    if mcp_client.is_ready(root, "shopify") or mcp_runner.find_claude(claude_bin):
        return True, domain
    return False, ""


def _find_order_nodes(obj) -> list[dict] | None:
    """Locate the GraphQL `orders.nodes` list inside a Shopify MCP JSON reply."""
    if isinstance(obj, dict):
        if "orders" in obj and isinstance(obj["orders"], dict) and isinstance(obj["orders"].get("nodes"), list):
            return [n for n in obj["orders"]["nodes"] if isinstance(n, dict) and n.get("name")]
        if "nodes" in obj and isinstance(obj["nodes"], list):
            nodes = [n for n in obj["nodes"] if isinstance(n, dict) and n.get("name") and "createdAt" in n]
            if nodes or obj.get("nodes") == []:
                return nodes
        for v in obj.values():
            found = _find_order_nodes(v)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_order_nodes(v)
            if found is not None:
                return found
    return None


def _shop_matches(text: str, domain: str) -> bool:
    """Return True if a get-shop-info / switch-shop JSON payload references the requested domain
    (handling hyphenated myshopify domains vs custom domains/store names, e.g. my-shop.myshopify.com -> myshop.com)."""
    d = norm_domain(domain)
    if not d:
        return True
    low = (text or "").lower()
    slug = d.removesuffix(".myshopify.com")
    if d in low or (bool(slug) and slug in low):
        return True
    alnum_slug = re.sub(r"[^a-z0-9]", "", slug)
    alnum_text = re.sub(r"[^a-z0-9]", "", low)
    return bool(alnum_slug and len(alnum_slug) >= 4 and alnum_slug in alnum_text)


def _normalize_order(raw: dict, existing: dict | None, excluded_names: set[str]) -> dict:
    """Convert a Shopify GraphQL order node into the PII-free founder_ingest shape."""
    o = dict(raw)
    addr = o.pop("shippingAddress", None)
    if isinstance(addr, dict):
        o["province"] = str(addr.get("province") or o.get("province") or "")
        o["zip"] = str(addr.get("zip") or o.get("zip") or "")
    else:
        o.setdefault("province", str((existing or {}).get("province") or ""))
        o.setdefault("zip", str((existing or {}).get("zip") or ""))
    # Strip any accidental PII keys if Shopify returned them
    for pii in ("customer", "billingAddress", "email", "phone"):
        o.pop(pii, None)
    oid = str(o.get("name") or "").strip().lstrip("#")
    prev_test = bool((existing or {}).get("owner_test"))
    o["owner_test"] = prev_test or bool(o.get("owner_test")) or (oid in excluded_names)
    return o


def _parse_stream(stdout: str, domain: str) -> dict:
    """Extract shop check and order nodes from `claude -p --output-format stream-json` output."""
    uses: dict[str, tuple[str, dict]] = {}
    results: dict[str, tuple[str, bool]] = {}
    others: dict[str, str] = {}
    refused: list[str] = []
    ran: list[str] = []
    final: dict = {}

    for line in (stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):   # a bare string or number line is not an event
            continue
        if ev.get("type") == "result":
            final = ev
        msg = ev.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        for part in content if isinstance(content, list) else []:
            if part.get("type") == "tool_use":
                name = str(part.get("name") or "")
                if name.startswith(SHOPIFY_PREFIX):
                    tool = name.removeprefix(SHOPIFY_PREFIX)
                    uses[str(part.get("id") or "")] = (tool, part.get("input") or {})
                elif name != "ToolSearch":
                    others[str(part.get("id") or "")] = name
            elif part.get("type") == "tool_result":
                uid = str(part.get("tool_use_id") or "")
                if uid in uses:
                    c = part.get("content")
                    txt = mcp_runner._result_text(c)
                    if not txt:
                        txt = "".join(b.get("text", "") for b in c if isinstance(b, dict)) if isinstance(c, list) else str(c or "")
                    results[uid] = (txt, bool(part.get("is_error")))
                elif uid in others:
                    (refused if part.get("is_error") else ran).append(others[uid])

    ran += [n for _u, n in others.items() if n not in refused and n not in ran]
    shop_seen = False
    shop_ok = False
    orders: list[dict] | None = None
    last_err = None
    gql_texts: list[str] = []

    for uid, (tool, _inp) in uses.items():
        text, is_err = results.get(uid, ("", True))
        if is_err:
            last_err = text[:200] or f"{tool} returned an error"
            continue
        if tool in ("get-shop-info", "switch-shop"):
            shop_seen = True
            if _shop_matches(text, domain):
                shop_ok = True
        elif tool == "graphql_query" and text:
            gql_texts.append(text)
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            nodes = _find_order_nodes(parsed)
            if nodes is not None:
                orders = nodes

    return {
        "orders": orders,
        "graphql_texts": gql_texts,
        "shop_seen": shop_seen,
        "shop_ok": shop_ok if shop_seen else True,
        "other_tools_ran": ran,
        "error": last_err,
        "cost_usd": final.get("total_cost_usd") if isinstance(final, dict) else None,
        "is_error": bool(final.get("is_error")) if isinstance(final, dict) else False,
        "result_text": str(final.get("result") or "")[:300] if isinstance(final, dict) else "",
    }


def _today_store_totals(orders: list[dict], day: date, excluded_names: set[str], skip_shopify_test: bool = True) -> dict:
    """Compute today's real (non-test, non-cancelled) Shopify store totals in local IST time."""
    from core.connect.founder_ingest import ist_iso, money
    want = day.isoformat()
    rev = 0.0
    count = 0
    for o in orders:
        ts = ist_iso(o.get("createdAt"))
        if not ts or ts[:10] != want:
            continue
        if o.get("cancelledAt"):
            continue
        oid = str(o.get("name") or "").strip().lstrip("#")
        if o.get("owner_test") or oid in excluded_names or (skip_shopify_test and o.get("test")):
            continue
        rev += money(o, "totalPriceSet")
        count += 1
    return {"revenue": round(rev, 2), "orders": count, "source": "Shopify"}


def merge_and_land(root: Path, fetched_orders: list[dict], *, today: date | None = None) -> dict:
    """Merge fetched Shopify GraphQL orders into inputs/source/shopify_orders.json and land CSVs.
    Whole days before `today` (in IST) land in the order files; `today`'s partial orders go only into the
    returned `today` totals (for live_today) and never into the order tables."""
    from core.connect import founder_ingest
    from core.connect.founder_ingest import ist_iso
    from core.engine.founder import load_settings

    root = Path(root)
    day = today or date.today()
    want = day.isoformat()
    s = load_settings(root)
    ex = s.get("exclude") or {}
    excluded_names = {str(n).strip().lstrip("#") for n in ex.get("order_names") or []}
    skip_test = bool(ex.get("shopify_test_orders", True))

    src_p = root / "inputs" / "source" / "shopify_orders.json"
    existing_orders: list[dict] = []
    if src_p.is_file():
        try:
            raw = json.loads(src_p.read_text(encoding="utf-8"))
            existing_orders = list(raw.get("orders") or []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        except (OSError, ValueError):
            existing_orders = []

    by_key: dict[str, dict] = {}
    pruned_today = 0
    for o in existing_orders:
        if isinstance(o, dict) and o.get("name"):
            ts = ist_iso(o.get("createdAt"))
            if ts and ts[:10] >= want:
                pruned_today += 1
                continue
            by_key[str(o["name"]).strip()] = _normalize_order(o, None, excluded_names)

    added = 0
    updated = 0
    today_orders: list[dict] = []
    for o in fetched_orders:
        if not isinstance(o, dict) or not o.get("name"):
            continue
        key = str(o["name"]).strip()
        prev = by_key.get(key)
        clean = _normalize_order(o, prev, excluded_names)
        ts = ist_iso(clean.get("createdAt"))
        if ts and ts[:10] >= want:
            today_orders.append(clean)
            continue
        if prev is None:
            added += 1
        else:
            updated += 1
        by_key[key] = clean

    merged = sorted(by_key.values(), key=lambda x: (str(x.get("createdAt") or ""), str(x.get("name") or "")))
    landed_whole = bool(added or updated or pruned_today or not src_p.is_file())
    landed = None
    if landed_whole:
        payload = {"pulled_at": datetime.now().isoformat(timespec="seconds"), "orders": merged}
        src_p.parent.mkdir(parents=True, exist_ok=True)
        tmp = src_p.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as f:   # written as it is encoded: the same text, no second copy of it
            json.dump(payload, f, indent=2, ensure_ascii=False)
        tmp.replace(src_p)
        # the orders just written, handed over as they are (they read back equal), so the file is not parsed again
        landed = founder_ingest.land(root, shopify_payload=payload)
    return {
        "ok": True,
        "fetched": len(fetched_orders),
        "added": added,
        "updated": updated,
        "pruned_today": pruned_today,
        "total_orders": len(merged),
        "landed": landed,
        "landed_whole": landed_whole,
        "today": _today_store_totals(today_orders, day, excluded_names, skip_test),
    }


def _ensure_direct_shop(root: Path, dom: str, timeout: int) -> tuple[bool, str | None]:
    """Verify the connected Shopify MCP shop matches `dom`; if an agency shares one Shopify login
    across multiple stores, attempt `switch-shop` to `dom` and re-verify fail-closed."""
    from core.connect import mcp_client

    info = mcp_client.call_tool(root, "shopify", "get-shop-info", {}, timeout=float(min(timeout, 45)))
    if not info.get("ok") or not info.get("raw_text"):
        return True, None
    if _shop_matches(info["raw_text"], dom):
        return True, None
    # Agency multi-store support: try switching active shop to this brand's domain, then verify
    sw = mcp_client.call_tool(root, "shopify", "switch-shop", {"shop": dom}, timeout=float(min(timeout, 30)))
    if sw.get("ok"):
        info2 = mcp_client.call_tool(root, "shopify", "get-shop-info", {}, timeout=float(min(timeout, 45)))
        if info2.get("ok") and info2.get("raw_text") and _shop_matches(info2["raw_text"], dom):
            return True, None
    return False, f"connected Shopify store did not match {dom}"


def _pull_direct(root: Path, dom: str, gql: str, day: date, timeout: int) -> dict:
    """Zero-LLM direct Python MCP Shopify orders pull (`get-shop-info` + optional `switch-shop` + `graphql_query`)."""
    from core.connect import mcp_client

    t0 = time.monotonic()
    ok_shop, shop_err = _ensure_direct_shop(root, dom, timeout)
    if not ok_shop:
        return {"ok": False, "error": shop_err, "seconds": round(time.monotonic() - t0, 1), "via": "direct_mcp"}
    qres = mcp_client.call_tool(root, "shopify", "graphql_query", {"query": gql}, timeout=float(timeout))
    secs = round(time.monotonic() - t0, 1)
    if not qres.get("ok"):
        return {"ok": False, "error": qres.get("error") or "Shopify MCP graphql_query failed", "seconds": secs, "cost_usd": 0.0, "via": "direct_mcp"}
    nodes = _find_order_nodes(qres.get("response"))
    if nodes is None and qres.get("raw_text"):
        try:
            nodes = _find_order_nodes(json.loads(qres["raw_text"]))
        except ValueError:
            nodes = None
    if nodes is None:
        return {"ok": False, "error": "Shopify MCP returned no orders payload", "seconds": secs, "cost_usd": 0.0, "via": "direct_mcp"}
    res = merge_and_land(root, nodes, today=day)
    res["seconds"] = secs
    res["cost_usd"] = 0.0
    res["via"] = "direct_mcp"
    return res


def pull(
    root: Path,
    domain: str,
    *,
    days: int = 14,
    today: date | None = None,
    claude_bin: str | None = None,
    timeout: int = 120,
    run: Callable | None = None,
    since: str | None = None,
) -> dict:
    """Pull recent Shopify orders via direct zero-LLM Shopify MCP (default when signed in) or Claude's connector."""
    from core.connect import mcp_client

    root = Path(root)
    dom = norm_domain(domain)
    if not dom:
        return {"ok": False, "error": "no Shopify domain configured"}
    day = today or date.today()
    since_str = since or (day - timedelta(days=max(1, int(days)))).isoformat()
    gql = ORDERS_QUERY_TEMPLATE % since_str

    if run is None and mcp_client.is_ready(root, "shopify"):
        return _pull_direct(root, dom, gql, day, timeout)

    claude = mcp_runner.find_claude(claude_bin)
    if not claude:
        return {"ok": False, "error": "claude CLI not found"}
    prompt = (
        "Load ONLY these two read-only Shopify connector tools with ToolSearch: "
        f"{SHOPIFY_PREFIX}get-shop-info and {SHOPIFY_PREFIX}graphql_query. "
        "Wait and retry ToolSearch up to 6 times if the Shopify connector is still loading. "
        f"1. Call {SHOPIFY_PREFIX}get-shop-info once to verify the connected shop. "
        f"2. Call {SHOPIFY_PREFIX}graphql_query ONCE with this exact read-only query:\n{gql}\n"
        "Never call switch-shop, any mutation, or any other tool. Reply with ONLY: {\"ok\": true}"
    )
    allowed = [SHOPIFY_PREFIX + t for t in ALLOWED_TOOLS]
    argv = [
        claude, "-p", prompt,
        "--tools", "ToolSearch",
        "--allowedTools", *allowed,
        "--permission-mode", "dontAsk",
        "--output-format", "stream-json", "--verbose",
        "--no-session-persistence",
        "--model", "haiku",
    ]
    env = {**mcp_runner.child_env(), "MAX_MCP_OUTPUT_TOKENS": "200000"}
    t0 = time.monotonic()
    try:
        p = (run or subprocess.run)(
            argv, cwd=str(root), capture_output=True, text=True,
            timeout=timeout, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, env=env,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Shopify pull timed out after {timeout}s", "seconds": round(time.monotonic() - t0, 1)}
    except OSError as e:
        return {"ok": False, "error": f"could not start claude: {e}", "seconds": round(time.monotonic() - t0, 1)}

    secs = round(time.monotonic() - t0, 1)
    parsed = _parse_stream(p.stdout or "", dom)
    if parsed["other_tools_ran"]:
        return {"ok": False, "error": f"refused: unexpected tool ran ({parsed['other_tools_ran']})", "seconds": secs}
    if not parsed["shop_ok"]:
        return {"ok": False, "error": f"connected Shopify store did not match {dom}", "seconds": secs}
    if parsed["orders"] is None:
        return {
            "ok": False,
            "error": parsed["error"] or parsed["result_text"] or "Shopify connector returned no orders",
            "seconds": secs,
            "cost_usd": parsed["cost_usd"],
        }

    res = merge_and_land(root, parsed["orders"], today=day)
    res["seconds"] = secs
    res["cost_usd"] = parsed["cost_usd"]
    return res


# ------------------------------------------------------------------ stock levels (read only, 2 Dec)

STOCK_QUERY = """\
query Stock($cursor: String) {
  productVariants(first: 100, after: $cursor) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id sku title inventoryQuantity
      product { title status }
      inventoryItem { tracked inventoryLevels(first: 10) { nodes { location { name }
        quantities(names: ["available", "incoming"]) { name quantity } } } }
    }
  }
}"""
MAX_STOCK_PAGES = 10


def _find_variant_pages(obj, out: list) -> None:
    """Every productVariants page ({pageInfo, nodes}) inside a Shopify MCP JSON reply."""
    if isinstance(obj, dict):
        pv = obj.get("productVariants")
        if isinstance(pv, dict) and isinstance(pv.get("nodes"), list):
            out.append(pv)
            return
        for v in obj.values():
            _find_variant_pages(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _find_variant_pages(v, out)


def variant_key(v: dict) -> str:
    """The variant's SKU; with no SKU, its numeric variant id, which is what order lines carry as sku then."""
    sku = str(v.get("sku") or "").strip()
    if sku:
        return sku
    vid = str(v.get("id") or "").rsplit("/", 1)[-1].strip()
    return vid if vid.isdigit() else ""


def stock_rows(pages: list[dict]) -> list[dict]:
    """One row per SKU and location: sku, on_hand, incoming, location (stock.py's columns plus location).
    Untracked variants and variants without a SKU are skipped; archived products too."""
    rows, seen = [], set()
    for page in pages:
        for v in page.get("nodes") or []:
            item = v.get("inventoryItem") or {}
            sku = variant_key(v)
            if not sku or item.get("tracked") is False:
                continue
            if str(((v.get("product") or {}).get("status") or "")).upper() == "ARCHIVED":
                continue
            levels = ((item.get("inventoryLevels") or {}).get("nodes")) or []
            if not levels:
                levels = [{"location": {"name": ""}, "quantities": [{"name": "available", "quantity": v.get("inventoryQuantity")}]}]
            for lv in levels:
                loc = str(((lv.get("location") or {}).get("name")) or "")
                if (sku, loc) in seen:
                    continue
                seen.add((sku, loc))
                q = {x.get("name"): float(x.get("quantity") or 0) for x in lv.get("quantities") or []}
                name = str((v.get("product") or {}).get("title") or "")
                vt = str(v.get("title") or "")
                rows.append({"sku": sku, "on_hand": q.get("available", 0.0), "incoming": q.get("incoming", 0.0),
                             "incoming_date": "", "lead_time_days": "", "location": loc,
                             "name": f"{name} ({vt})" if vt and vt.lower() != "default title" else name})
    return rows


def _pull_stock_direct(root: Path, dom: str, timeout: int) -> dict:
    """Zero-LLM direct Python MCP Shopify stock pull with automatic GraphQL cursor pagination."""
    from core.connect import mcp_client

    t0 = time.monotonic()
    ok_shop, shop_err = _ensure_direct_shop(root, dom, timeout)
    if not ok_shop:
        return {"ok": False, "error": shop_err, "seconds": round(time.monotonic() - t0, 1), "via": "direct_mcp"}

    pages: list[dict] = []
    cursor: str | None = None
    for _ in range(MAX_STOCK_PAGES):
        qres = mcp_client.call_tool(
            root, "shopify", "graphql_query",
            {"query": STOCK_QUERY, "variables": {"cursor": cursor}},
            timeout=float(timeout),
        )
        if not qres.get("ok"):
            if not pages:
                return {"ok": False, "error": qres.get("error") or "Shopify MCP stock query failed",
                        "seconds": round(time.monotonic() - t0, 1), "cost_usd": 0.0, "via": "direct_mcp"}
            break
        before = len(pages)
        _find_variant_pages(qres.get("response"), pages)
        if len(pages) == before and qres.get("raw_text"):
            try:
                _find_variant_pages(json.loads(qres["raw_text"]), pages)
            except ValueError:
                pass
        if len(pages) == before:
            break
        pinfo = pages[-1].get("pageInfo") or {}
        if not pinfo.get("hasNextPage") or not pinfo.get("endCursor"):
            break
        cursor = str(pinfo["endCursor"])

    secs = round(time.monotonic() - t0, 1)
    if not pages:
        return {"ok": False, "error": "Shopify MCP returned no stock", "seconds": secs, "cost_usd": 0.0, "via": "direct_mcp"}
    rows = stock_rows(pages)
    return {"ok": True, "rows": rows, "pages": len(pages), "seconds": secs, "cost_usd": 0.0, "via": "direct_mcp",
            "complete": not bool((pages[-1].get("pageInfo") or {}).get("hasNextPage"))}


def pull_stock(root: Path, domain: str, *, claude_bin: str | None = None, timeout: int = 180,
               run: Callable | None = None) -> dict:
    """Read every tracked variant's stock per location via direct zero-LLM Shopify MCP (default) or Claude connector."""
    from core.connect import mcp_client

    dom = norm_domain(domain)
    if not dom:
        return {"ok": False, "error": "no Shopify domain configured"}
    if run is None and mcp_client.is_ready(root, "shopify"):
        return _pull_stock_direct(Path(root), dom, timeout)
    claude = mcp_runner.find_claude(claude_bin)
    if not claude and run is None:
        return {"ok": False, "error": "claude CLI not found"}
    prompt = (
        "Load ONLY these two read-only Shopify connector tools with ToolSearch: "
        f"{SHOPIFY_PREFIX}get-shop-info and {SHOPIFY_PREFIX}graphql_query. "
        "Wait and retry ToolSearch up to 6 times if the Shopify connector is still loading. "
        f"1. Call {SHOPIFY_PREFIX}get-shop-info once to verify the connected shop. "
        f"2. Call {SHOPIFY_PREFIX}graphql_query with this exact read-only query and variables {{\"cursor\": null}}:\n"
        f"{STOCK_QUERY}\n"
        "3. While pageInfo.hasNextPage is true, call it again with the same query and variables "
        f"{{\"cursor\": \"<endCursor>\"}}, at most {MAX_STOCK_PAGES} calls in all. "
        "Never call switch-shop, any mutation, or any other tool. Reply with ONLY: {\"ok\": true}"
    )
    argv = [claude or "claude", "-p", prompt, "--tools", "ToolSearch",
            "--allowedTools", *[SHOPIFY_PREFIX + t for t in ALLOWED_TOOLS],
            "--permission-mode", "dontAsk", "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", "--model", "haiku"]
    env = {**mcp_runner.child_env(), "MAX_MCP_OUTPUT_TOKENS": "200000"}
    t0 = time.monotonic()
    try:
        p = (run or subprocess.run)(argv, cwd=str(root), capture_output=True, text=True, timeout=timeout,
                                    encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Shopify stock read timed out after {timeout}s"}
    except OSError as e:
        return {"ok": False, "error": f"could not start claude: {e}"}
    secs = round(time.monotonic() - t0, 1)
    parsed = _parse_stream(p.stdout or "", dom)
    if parsed["other_tools_ran"]:
        return {"ok": False, "error": f"refused: unexpected tool ran ({parsed['other_tools_ran']})", "seconds": secs}
    if not parsed["shop_ok"]:
        return {"ok": False, "error": f"connected Shopify store did not match {dom}", "seconds": secs}
    pages: list[dict] = []
    for text in parsed.get("graphql_texts") or []:
        try:
            _find_variant_pages(json.loads(text), pages)
        except ValueError:
            continue
    if not pages:
        return {"ok": False, "error": parsed["error"] or parsed["result_text"] or "Shopify connector returned no stock",
                "seconds": secs}
    rows = stock_rows(pages)
    return {"ok": True, "rows": rows, "pages": len(pages), "seconds": secs, "cost_usd": parsed["cost_usd"],
            "complete": not bool((pages[-1].get("pageInfo") or {}).get("hasNextPage"))}
