"""Read-only order pulls from store APIs into inputs/order_lines.csv: Shopify Admin GraphQL and WooCommerce REST.

Incremental: only orders created or changed since the last pull (minus a 3-day overlap, because a refund or a status
change touches an old order). State lives in inputs/.store_pull_state.json. Customers come in as an id that is hashed
with the brand id at once; names, emails, phones and addresses are never requested.

Besides the order lines, each pull writes one row per order to inputs/order_channels.csv: the store's own sales
channel, the landing page (path and utm_* only, every other query value dropped), the referrer's host, which ad click
id the landing page carried (fbclid, gclid, ttclid...), the first and last visit's UTMs, and the channel that brought
the order (core/connect/ad_channels.classify). core/engine/blended.py uses it to tell Meta's orders from the rest.

Setup (SETUP below is the same text the console shows, with each step ticked when it is done):
    Shopify      Settings > Apps and sales channels > Develop apps > Create an app. Admin API scopes: read_orders
                 (required), read_all_orders (orders older than 60 days; Shopify asks why), read_products (product
                 type), read_customers (only so a repeat buyer is known; the id is hashed at once). Install the app and
                 copy the Admin API access token: SHOPIFY_ACCESS_TOKEN in the brand's .env, store.domain in
                 connections.yaml (yourshop.myshopify.com).
    WooCommerce  WooCommerce > Settings > Advanced > REST API > Add key, permission Read. WOO_CONSUMER_KEY and
                 WOO_CONSUMER_SECRET in .env, store.domain = the site. The site must use HTTPS. Order attribution
                 (source, UTMs, landing page) needs WooCommerce 8.5 or newer with Order Attribution on.

Hardening: Shopify pages by cursor (100 orders a page), waits and retries when Shopify says it is throttled, falls
back to a smaller query if the store's API version lacks a field, skips test orders, and warns about an order with
more than 100 lines. Refunds land on the line they refund (Shopify refund lines), the rest (shipping, an order-level
refund) on line 1, so the order's refund total always matches the store. WooCommerce pages by page number until a
short page, asks for every status, and turns an error answer into a plain message.

The HTTP layer is injectable (transport=, sleep=), so tests run on recorded answers and never touch a real store.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx
import pandas as pd

from core.connect.ad_channels import classify
from core.connect.landing import ORDER_COLUMNS, merge_rows

SHOPIFY_API_VERSION = "2026-10"
OVERLAP = timedelta(days=3)
MAX_RETRIES = 5
Transport = Callable[[str, str, dict, dict | None], dict]  # (method, url, headers, json_body) -> parsed JSON

CHANNEL_FILE = "inputs/order_channels.csv"
CHANNEL_COLUMNS = ["order_id", "order_ts", "store", "sales_channel", "source_name", "landing_path", "referrer_host", "click_id",
                   "first_utm_source", "first_utm_medium", "first_utm_campaign", "utm_source", "utm_medium", "utm_campaign",
                   "ad_channel"]
CLICK_IDS = ("fbclid", "gclid", "gbraid", "wbraid", "ttclid", "sccid", "msclkid")

_LINES = """
      lineItems(first: 100) {
        pageInfo { hasNextPage }
        nodes { id sku name quantity product { productType }
                discountedTotalSet { shopMoney { amount } } totalDiscountSet { shopMoney { amount } } }
      }"""
_UTM = "utmParameters { source medium campaign content }"
# The full query: refunds by line, the sales channel, the landing page and referrer of the first and last visit.
SHOPIFY_QUERY = """
query Orders($cursor: String, $q: String) {
  orders(first: 100, after: $cursor, query: $q, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes {
      name createdAt updatedAt displayFinancialStatus cancelledAt test
      paymentGatewayNames sourceName
      channelInformation { channelDefinition { channelName } }
      customer { id }
      customerJourneySummary {
        firstVisit { landingPage referrerUrl %s }
        lastVisit { landingPage referrerUrl %s }
      }
      totalRefundedSet { shopMoney { amount } }
      refunds(first: 50) {
        totalRefundedSet { shopMoney { amount } }
        refundLineItems(first: 100) { nodes { lineItem { id } subtotalSet { shopMoney { amount } } } }
      }%s
    }
  }
}""" % (_UTM, _UTM, _LINES)
# The fallback when a store's API version refuses a field of the full query: what every version has had for years.
SHOPIFY_QUERY_BASIC = """
query Orders($cursor: String, $q: String) {
  orders(first: 100, after: $cursor, query: $q, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes {
      name createdAt updatedAt displayFinancialStatus cancelledAt
      paymentGatewayNames
      customer { id }
      customerJourneySummary { lastVisit { %s } }
      totalRefundedSet { shopMoney { amount } }%s
    }
  }
}""" % (_UTM, _LINES)

SETUP = {
    "shopify_api": {
        "label": "Shopify", "env": ["SHOPIFY_ACCESS_TOKEN"],
        "scopes": [("read_orders", "required: the orders"), ("read_all_orders", "orders older than 60 days"),
                   ("read_products", "product type on each line"),
                   ("read_customers", "only to know a repeat buyer; the id is hashed at once")],
        "steps": ["In Shopify admin open Settings > Apps and sales channels > Develop apps, and make an app.",
                  "Give it the Admin API scopes read_orders, read_all_orders, read_products and read_customers. Nothing that writes.",
                  "Install the app and copy the Admin API access token into the brand's .env as SHOPIFY_ACCESS_TOKEN=.",
                  "In connections.yaml set store: {route: shopify_api, domain: yourshop.myshopify.com}.",
                  "Run the sync. The first pull reads every order; after that only orders that changed."],
    },
    "woocommerce_api": {
        "label": "WooCommerce", "env": ["WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"],
        "scopes": [("Read", "the key's permission: read only")],
        "steps": ["In WordPress open WooCommerce > Settings > Advanced > REST API and add a key with permission Read.",
                  "Copy the consumer key and secret into the brand's .env as WOO_CONSUMER_KEY= and WOO_CONSUMER_SECRET=.",
                  "In connections.yaml set store: {route: woocommerce_api, domain: shop.example.com}. The site must use HTTPS.",
                  "For Meta vs other channels per order, use WooCommerce 8.5 or newer with Order Attribution on "
                  "(WooCommerce > Settings > Advanced > Features).",
                  "Run the sync. The first pull reads every order; after that only orders that changed."],
    },
}


def _http(method: str, url: str, headers: dict, body: dict | None) -> dict | list:
    for attempt in range(MAX_RETRIES):
        with httpx.Client(timeout=60) as c:
            r = c.request(method, url, headers=headers, json=body)
        if r.status_code in (429, 502, 503) and attempt < MAX_RETRIES - 1:
            time.sleep(float(r.headers.get("Retry-After") or 2 ** attempt))
            continue
        if r.status_code >= 400:
            try:
                j = r.json()
                msg = j.get("message") or j.get("errors") or j.get("code") if isinstance(j, dict) else j
            except ValueError:
                msg = r.text[:200]
            raise RuntimeError(f"HTTP {r.status_code} from {urlparse(url).netloc}: {str(msg)[:200]}")
        return r.json()
    raise RuntimeError("the store kept saying it was busy; the next sync tries again")


def _hash(brand: str, x) -> str:
    return "" if x in (None, "") else hashlib.sha256(f"{brand}:{x}".encode()).hexdigest()[:20]


def _state(brand_root: Path) -> tuple[Path, dict]:
    p = Path(brand_root) / "inputs" / ".store_pull_state.json"
    return p, (json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})


def _since(state: dict, key: str) -> str | None:
    last = state.get(key)
    return (datetime.fromisoformat(last) - OVERLAP).isoformat() if last else None


def landing_parts(url) -> tuple[str, str, dict]:
    """A landing URL -> (path plus utm_* only, the ad click id it carried, its utm values). Every other query value
    (an email in a link, a discount code, a token) is dropped before anything is saved."""
    if not url:
        return "", "", {}
    u = urlparse(str(url) if "://" in str(url) else "https://x" + ("" if str(url).startswith("/") else "/") + str(url))
    q = parse_qsl(u.query, keep_blank_values=False)
    utm = {k.lower(): v for k, v in q if k.lower().startswith("utm_")}
    click = next((k.lower() for k, _ in q if k.lower() in CLICK_IDS), "")
    path = (u.path or "/")[:200]
    keep = {k: v[:100] for k, v in utm.items() if k in ("utm_source", "utm_medium", "utm_campaign", "utm_content")}
    return path + ("?" + urlencode(keep) if keep else ""), click, utm


def referrer_host(url) -> str:
    if not url:
        return ""
    return (urlparse(str(url) if "://" in str(url) else "https://" + str(url)).netloc or "").lower()[:100]


def _channel_row(order_id, ts, store, sales_channel, source_name, landing, referrer, first_utm: dict, last_utm: dict,
                 source_type="") -> dict:
    path, click, lp_utm = landing_parts(landing)
    last = {k: (last_utm.get(k) or lp_utm.get("utm_" + k) or "") for k in ("source", "medium", "campaign")}
    ref = referrer_host(referrer)
    return {"order_id": order_id, "order_ts": ts, "store": store, "sales_channel": sales_channel or "", "source_name": source_name or "",
            "landing_path": path, "referrer_host": ref, "click_id": click,
            "first_utm_source": first_utm.get("source") or "", "first_utm_medium": first_utm.get("medium") or "",
            "first_utm_campaign": first_utm.get("campaign") or "",
            "utm_source": last["source"], "utm_medium": last["medium"], "utm_campaign": last["campaign"],
            "ad_channel": classify(last["source"], last["medium"], click, ref, source_type)}


# ------------------------------------------------------------------ Shopify

def _money(x) -> float:
    return float(((x or {}).get("shopMoney") or {}).get("amount") or 0)


def shopify_rows(order: dict, brand: str) -> list[dict]:
    journey = order.get("customerJourneySummary") or {}
    utm = ((journey.get("lastVisit") or {}).get("utmParameters") or {})
    refunded = _money(order.get("totalRefundedSet"))
    by_line: dict[str, float] = {}
    for rf in order.get("refunds") or []:
        for rl in ((rf.get("refundLineItems") or {}).get("nodes") or []):
            lid = str(((rl.get("lineItem") or {}).get("id")) or "")
            by_line[lid] = by_line.get(lid, 0.0) + _money(rl.get("subtotalSet"))
    lines = order["lineItems"]["nodes"]
    per_line = bool(by_line) and any(str(li.get("id")) in by_line for li in lines)
    rest = round(refunded - sum(by_line.get(str(li.get("id")), 0.0) for li in lines), 2) if per_line else refunded
    cod = any("cash on delivery" in g.lower() or g.lower() == "cod" for g in order.get("paymentGatewayNames") or [])
    rows = []
    for i, li in enumerate(lines, start=1):
        line_ref = by_line.get(str(li.get("id")), 0.0) if per_line else 0.0
        refund = line_ref + (max(rest, 0.0) if i == 1 else 0.0)
        rows.append({
            "order_id": order["name"], "line_id": i, "customer_id": _hash(brand, (order.get("customer") or {}).get("id")),
            "order_ts": order["createdAt"], "sku": li.get("sku") or "", "product_name": li.get("name") or "",
            "product_group": "All", "product_type": ((li.get("product") or {}).get("productType")) or "Other",
            "quantity": li.get("quantity") or 0,
            "price": float(li["discountedTotalSet"]["shopMoney"]["amount"]),
            "discount": float(li["totalDiscountSet"]["shopMoney"]["amount"]),
            "payment_mode": "cod" if cod else "prepaid",
            "status": "cancelled" if order.get("cancelledAt") else str(order.get("displayFinancialStatus") or "").lower(),
            # with refund lines, only the refunded lines count as returned; without them, any refund marks the order
            "returned": line_ref > 0 if per_line else refunded > 0, "refund": round(refund, 2),
            "utm_source": utm.get("source") or "", "utm_medium": utm.get("medium") or "",
            "utm_campaign": utm.get("campaign") or "", "utm_content": utm.get("content") or ""})
    return rows


def shopify_channel_row(order: dict) -> dict:
    j = order.get("customerJourneySummary") or {}
    first, last = j.get("firstVisit") or {}, j.get("lastVisit") or {}
    chan = ((order.get("channelInformation") or {}).get("channelDefinition") or {}).get("channelName")
    return _channel_row(order["name"], order["createdAt"], "shopify", chan or order.get("sourceName"), order.get("sourceName"),
                        last.get("landingPage") or first.get("landingPage"), last.get("referrerUrl") or first.get("referrerUrl"),
                        first.get("utmParameters") or {}, last.get("utmParameters") or {})


def _field_missing(errors) -> bool:
    text = json.dumps(errors).lower()
    return "doesn't exist on type" in text or "undefinedfield" in text or "field_not_found" in text


def _throttled(errors) -> bool:
    return "throttled" in json.dumps(errors).lower()


def pull_shopify(brand_root: Path, domain: str, token: str, transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> dict:
    transport = transport or _http
    p, state = _state(brand_root)
    since = _since(state, "shopify_updated_at")
    url = f"https://{domain}/admin/api/{SHOPIFY_API_VERSION}/graphql.json"
    headers = {"X-Shopify-Access-Token": token, "Content-Type": "application/json"}
    query = SHOPIFY_QUERY_BASIC if state.get("shopify_query") == "basic" else SHOPIFY_QUERY
    rows, chans, warnings, cursor, newest, tries, skipped = [], [], [], None, state.get("shopify_updated_at"), 0, 0
    while True:
        data = transport("POST", url, headers, {"query": query,
                                                "variables": {"cursor": cursor, "q": f"updated_at:>='{since}'" if since else None}})
        if data.get("errors"):
            if _throttled(data["errors"]) and tries < MAX_RETRIES:
                tries += 1
                sleep(2 ** tries)
                continue
            if _field_missing(data["errors"]) and query is SHOPIFY_QUERY:
                query, state["shopify_query"] = SHOPIFY_QUERY_BASIC, "basic"
                warnings.append("This store's API version lacks a field of the full query: pulled without refund lines and landing pages.")
                continue
            raise RuntimeError(f"Shopify refused the query: {data['errors']}")
        tries = 0
        page = data["data"]["orders"]
        for o in page["nodes"]:
            newest = max(newest or o["updatedAt"], o["updatedAt"])
            if o.get("test"):
                skipped += 1
                continue
            if ((o.get("lineItems") or {}).get("pageInfo") or {}).get("hasNextPage"):
                warnings.append(f"Order {o['name']} has more than 100 lines; only the first 100 were read.")
            rows += shopify_rows(o, Path(brand_root).name)
            chans.append(shopify_channel_row(o))
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    out = _land(brand_root, rows, p, state, "shopify_updated_at", newest, chans)
    if skipped:
        out["test_orders_skipped"] = skipped
    if warnings:
        out["warnings"] = warnings[:20]
    return out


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


def woo_channel_row(order: dict) -> dict:
    meta = {m.get("key"): m.get("value") for m in order.get("meta_data") or []}
    a = lambda k: meta.get(f"_wc_order_attribution_{k}") or ""  # noqa: E731
    utm = {"source": a("utm_source"), "medium": a("utm_medium"), "campaign": a("utm_campaign")}
    return _channel_row(str(order["id"]), order["date_created_gmt"] + "Z", "woocommerce", order.get("created_via") or "",
                        a("source_type"), a("session_entry"), a("referrer"), {}, utm, source_type=a("source_type"))


WOO_FIELDS = ("id,customer_id,date_created_gmt,date_modified_gmt,status,payment_method,created_via,line_items,refunds,meta_data")


def pull_woocommerce(brand_root: Path, site: str, key: str, secret: str, transport: Transport | None = None,
                     max_pages: int = 2000) -> dict:
    transport = transport or _http
    p, state = _state(brand_root)
    since = _since(state, "woo_modified_gmt")
    rows, chans, page, newest = [], [], 1, state.get("woo_modified_gmt")
    # Keys go in the Authorization header (HTTPS), never in the URL, so they cannot end up in a log.
    auth = {"Authorization": "Basic " + base64.b64encode(f"{key}:{secret}".encode()).decode()}
    base = f"https://{site.removeprefix('https://').removeprefix('http://').rstrip('/')}/wp-json/wc/v3/orders"
    while page <= max_pages:
        q = f"?per_page=100&page={page}&status=any&orderby=modified&order=asc&_fields={WOO_FIELDS}"
        if since:
            q += f"&modified_after={since[:19]}&dates_are_gmt=true"
        batch = transport("GET", base + q, auth, None)
        if isinstance(batch, dict):  # WooCommerce answers an error as one object: {code, message}
            raise RuntimeError(f"WooCommerce refused the request: {batch.get('message') or batch.get('code') or batch}")
        for o in batch:
            rows += woo_rows(o, Path(brand_root).name)
            chans.append(woo_channel_row(o))
            newest = max(newest or o["date_modified_gmt"], o["date_modified_gmt"])
        if len(batch) < 100:
            break
        page += 1
    return _land(brand_root, rows, p, state, "woo_modified_gmt", newest, chans)


def _land(brand_root: Path, rows: list[dict], state_path: Path, state: dict, key: str, newest: str | None,
          chans: list[dict] | None = None) -> dict:
    if rows:
        df = pd.DataFrame(rows)[ORDER_COLUMNS]
        stats = merge_rows(Path(brand_root) / "inputs" / "order_lines.csv", df.astype(str), ["order_id", "line_id"])
    else:
        stats = {"added": 0, "changed": 0, "dropped": 0}
    if chans:
        cdf = pd.DataFrame(chans)[CHANNEL_COLUMNS].drop_duplicates("order_id", keep="last")
        stats["order_channels"] = merge_rows(Path(brand_root) / CHANNEL_FILE, cdf.astype(str), ["order_id"])["total"]
    if newest:
        state[key] = newest
        state["pulled_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return stats


# ------------------------------------------------------------------ setup checklist

def setup_status(brand_root: Path, conn: dict | None = None) -> dict:
    """The store's setup steps with what is done: for the console (Channels mix) and the Sources screen."""
    from core.connect import connections  # noqa: PLC0415
    root = Path(brand_root)
    conn = conn or connections.load(root)
    route = conn["store"]["route"]
    keys = connections.env(root)
    _, state = _state(root)
    chan = root / CHANNEL_FILE
    n_chan = 0
    tagged = 0
    if chan.exists():
        c = pd.read_csv(chan, dtype=str, keep_default_na=False)
        n_chan = len(c)
        tagged = int(c.ad_channel.isin(["meta", "google_ads", "tiktok", "snap", "pinterest", "affiliate", "influencer", "other_paid"]).sum()) \
            if "ad_channel" in c else 0
    out = {"route": route, "orders_with_channel": n_chan, "orders_from_ads": tagged, "pulled_at": state.get("pulled_at"),
           "query": state.get("shopify_query", "full") if route == "shopify_api" else None, "routes": {}}
    for rid, spec in SETUP.items():
        env_ok = all(keys.get(k) for k in spec["env"])
        on = route == rid
        done = [True, on and env_ok, on and env_ok, on and bool(conn["store"].get("domain")), on and bool(state.get("pulled_at"))]
        if rid == "woocommerce_api":
            done = [on and env_ok, on and env_ok, on and bool(conn["store"].get("domain")), on and n_chan > 0, on and bool(state.get("pulled_at"))]
        else:
            done[0] = on
        out["routes"][rid] = {"label": spec["label"], "in_use": on,
                              "env": [{"name": k, "set": bool(keys.get(k))} for k in spec["env"]],
                              "scopes": [{"name": s, "why": w} for s, w in spec["scopes"]],
                              "steps": [{"text": t, "done": bool(d)} for t, d in zip(spec["steps"], done)]}
    return out
