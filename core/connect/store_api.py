"""Read-only order pulls from store APIs into inputs/order_lines.csv: Shopify Admin GraphQL and WooCommerce REST.

Incremental: only orders created or changed since the last pull (minus a 3-day overlap, because a refund or a status
change touches an old order). State lives in inputs/.store_pull_state.json. Customers come in as an id that is hashed
with the brand id at once; names, emails, phones and addresses are never requested.

Keys (in the brand's own .env, never in a file in git):
    SHOPIFY_ACCESS_TOKEN      Admin API token with read_orders only (Settings > Apps > Develop apps)
    WOO_CONSUMER_KEY, WOO_CONSUMER_SECRET   WooCommerce > Settings > Advanced > REST API, permission Read

The HTTP layer is injectable (transport=), so tests run on recorded answers and never touch a real store.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import httpx
import pandas as pd

from core.connect.landing import ORDER_COLUMNS, merge_rows

SHOPIFY_API_VERSION = "2026-10"
OVERLAP = timedelta(days=3)
Transport = Callable[[str, str, dict, dict | None], dict]  # (method, url, headers, json_body) -> parsed JSON

SHOPIFY_QUERY = """
query Orders($cursor: String, $q: String) {
  orders(first: 100, after: $cursor, query: $q, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes {
      name createdAt updatedAt displayFinancialStatus cancelledAt
      paymentGatewayNames
      customer { id }
      customerJourneySummary { lastVisit { utmParameters { source medium campaign content } } }
      totalRefundedSet { shopMoney { amount } }
      lineItems(first: 100) {
        nodes { id sku name quantity product { productType }
                discountedTotalSet { shopMoney { amount } } totalDiscountSet { shopMoney { amount } } }
      }
    }
  }
}"""


def _http(method: str, url: str, headers: dict, body: dict | None) -> dict:
    with httpx.Client(timeout=60) as c:
        r = c.request(method, url, headers=headers, json=body)
        r.raise_for_status()
        return r.json()


def _hash(brand: str, x) -> str:
    return "" if x in (None, "") else hashlib.sha256(f"{brand}:{x}".encode()).hexdigest()[:20]


def _state(brand_root: Path) -> tuple[Path, dict]:
    p = Path(brand_root) / "inputs" / ".store_pull_state.json"
    return p, (json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})


def _since(state: dict, key: str) -> str | None:
    last = state.get(key)
    return (datetime.fromisoformat(last) - OVERLAP).isoformat() if last else None


# ------------------------------------------------------------------ Shopify

def shopify_rows(order: dict, brand: str) -> list[dict]:
    utm = (((order.get("customerJourneySummary") or {}).get("lastVisit") or {}).get("utmParameters") or {})
    refunded = float(((order.get("totalRefundedSet") or {}).get("shopMoney") or {}).get("amount") or 0)
    cod = any("cash on delivery" in g.lower() or g.lower() == "cod" for g in order.get("paymentGatewayNames") or [])
    rows = []
    for i, li in enumerate(order["lineItems"]["nodes"], start=1):
        rows.append({
            "order_id": order["name"], "line_id": i, "customer_id": _hash(brand, (order.get("customer") or {}).get("id")),
            "order_ts": order["createdAt"], "sku": li.get("sku") or "", "product_name": li.get("name") or "",
            "product_group": "All", "product_type": ((li.get("product") or {}).get("productType")) or "Other",
            "quantity": li.get("quantity") or 0,
            "price": float(li["discountedTotalSet"]["shopMoney"]["amount"]),
            "discount": float(li["totalDiscountSet"]["shopMoney"]["amount"]),
            "payment_mode": "cod" if cod else "prepaid",
            "status": "cancelled" if order.get("cancelledAt") else str(order.get("displayFinancialStatus") or "").lower(),
            "returned": refunded > 0, "refund": refunded if i == 1 else 0,
            "utm_source": utm.get("source") or "", "utm_medium": utm.get("medium") or "",
            "utm_campaign": utm.get("campaign") or "", "utm_content": utm.get("content") or ""})
    return rows


def pull_shopify(brand_root: Path, domain: str, token: str, transport: Transport | None = None) -> dict:
    transport = transport or _http
    p, state = _state(brand_root)
    since = _since(state, "shopify_updated_at")
    url = f"https://{domain}/admin/api/{SHOPIFY_API_VERSION}/graphql.json"
    headers = {"X-Shopify-Access-Token": token, "Content-Type": "application/json"}
    rows, cursor, newest = [], None, state.get("shopify_updated_at")
    while True:
        data = transport("POST", url, headers, {"query": SHOPIFY_QUERY,
                                                "variables": {"cursor": cursor, "q": f"updated_at:>='{since}'" if since else None}})
        if data.get("errors"):
            raise RuntimeError(f"Shopify refused the query: {data['errors']}")
        page = data["data"]["orders"]
        for o in page["nodes"]:
            rows += shopify_rows(o, Path(brand_root).name)
            newest = max(newest or o["updatedAt"], o["updatedAt"])
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    return _land(brand_root, rows, p, state, "shopify_updated_at", newest)


# ------------------------------------------------------------------ WooCommerce

def woo_rows(order: dict, brand: str) -> list[dict]:
    meta = {m.get("key"): m.get("value") for m in order.get("meta_data") or []}
    refunded = sum(abs(float(r.get("total") or 0)) for r in order.get("refunds") or [])
    rows = []
    for i, li in enumerate(order.get("line_items") or [], start=1):
        total, subtotal = float(li.get("total") or 0), float(li.get("subtotal") or 0)
        rows.append({
            "order_id": str(order["id"]), "line_id": i, "customer_id": _hash(brand, order.get("customer_id") or None),
            "order_ts": order["date_created_gmt"] + "Z", "sku": li.get("sku") or "", "product_name": li.get("name") or "",
            "product_group": "All", "product_type": "Other", "quantity": li.get("quantity") or 0,
            "price": total + float(li.get("total_tax") or 0), "discount": max(subtotal - total, 0),
            "payment_mode": "cod" if order.get("payment_method") == "cod" else "prepaid",
            "status": order.get("status", ""), "returned": refunded > 0, "refund": refunded if i == 1 else 0,
            "utm_source": meta.get("_wc_order_attribution_utm_source", ""), "utm_medium": meta.get("_wc_order_attribution_utm_medium", ""),
            "utm_campaign": meta.get("_wc_order_attribution_utm_campaign", ""), "utm_content": meta.get("_wc_order_attribution_utm_content", "")})
    return rows


def pull_woocommerce(brand_root: Path, site: str, key: str, secret: str, transport: Transport | None = None) -> dict:
    transport = transport or _http
    p, state = _state(brand_root)
    since = _since(state, "woo_modified_gmt")
    rows, page, newest = [], 1, state.get("woo_modified_gmt")
    # Keys go in the Authorization header (HTTPS), never in the URL, so they cannot end up in a log.
    auth = {"Authorization": "Basic " + base64.b64encode(f"{key}:{secret}".encode()).decode()}
    base = f"https://{site.removeprefix('https://').rstrip('/')}/wp-json/wc/v3/orders"
    while True:
        q = f"?per_page=100&page={page}&orderby=modified&order=asc&_fields=id,customer_id,date_created_gmt,date_modified_gmt,status," \
            f"payment_method,line_items,refunds,meta_data"
        if since:
            q += f"&modified_after={since[:19]}"
        batch = transport("GET", base + q, auth, None)
        for o in batch:
            rows += woo_rows(o, Path(brand_root).name)
            newest = max(newest or o["date_modified_gmt"], o["date_modified_gmt"])
        if len(batch) < 100:
            break
        page += 1
    return _land(brand_root, rows, p, state, "woo_modified_gmt", newest)


def _land(brand_root: Path, rows: list[dict], state_path: Path, state: dict, key: str, newest: str | None) -> dict:
    if rows:
        df = pd.DataFrame(rows)[ORDER_COLUMNS]
        stats = merge_rows(Path(brand_root) / "inputs" / "order_lines.csv", df.astype(str), ["order_id", "line_id"])
    else:
        stats = {"added": 0, "changed": 0, "dropped": 0}
    if newest:
        state[key] = newest
        state["pulled_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return stats
