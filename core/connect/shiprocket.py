"""Read-only Shiprocket API v2 shipments puller -> clients/<brand>/inputs/shipments.csv.

Authenticates with a Shiprocket API user (SHIPROCKET_EMAIL + SHIPROCKET_PASSWORD in clients/<brand>/.env),
pages GET /v1/external/orders over the last N days, strips all PII (names, phones, street addresses),
normalises statuses through core.engine.shipping.clean(), and merges into inputs/shipments.csv.

Never creates, cancels, or modifies any Shiprocket order or shipment.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

from core.engine import shipping

BASE_URL = "https://apiv2.shiprocket.in/v1/external"
DEFAULT_DAYS = 90
MAX_PAGES = 40
PER_PAGE = 100


def _http_json(method: str, url: str, headers: dict | None = None, body: dict | None = None) -> dict:
    hdrs = {"Accept": "application/json", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw or "{}")


def authenticate(email: str, password: str, transport: Callable | None = None) -> str:
    """Exchange Shiprocket API user email & password for a short-lived Bearer token."""
    call = transport or _http_json
    if not email or not password:
        raise ValueError("SHIPROCKET_EMAIL and SHIPROCKET_PASSWORD are required")
    res = call("POST", f"{BASE_URL}/auth/login", {}, {"email": email, "password": password})
    token = (res or {}).get("token")
    if not token:
        msg = (res or {}).get("message") or "Shiprocket login did not return a token"
        raise RuntimeError(str(msg)[:240])
    return str(token)


def _extract_row(order: dict) -> dict | None:
    """Map one Shiprocket order object to the PII-free shipments contract row."""
    if not isinstance(order, dict):
        return None
    oid = str(order.get("channel_order_id") or order.get("order_id") or order.get("id") or "").strip().lstrip("#")
    if not oid:
        return None
    shipments = order.get("shipments")
    if isinstance(shipments, dict):
        sh = shipments
    elif isinstance(shipments, list) and shipments and isinstance(shipments[0], dict):
        sh = shipments[0]
    else:
        sh = {}
    status_raw = (
        sh.get("status")
        or order.get("status")
        or order.get("status_code")
        or "in_transit"
    )
    ship_date = str(sh.get("shipped_date") or sh.get("pickup_scheduled_date") or order.get("created_at") or "")[:10]
    status_date = str(sh.get("delivered_date") or sh.get("rto_delivered_date") or order.get("updated_at") or ship_date)[:10]
    cost = sh.get("cost") or sh.get("freight_charges") or order.get("shipping_charges") or ""
    courier = sh.get("courier") or sh.get("courier_name") or order.get("courier_name") or ""
    pay = order.get("payment_method") or order.get("payment_mode") or ""
    return {
        "order_id": oid,
        "ship_date": ship_date,
        "pincode": str(order.get("customer_pincode") or sh.get("pincode") or "").strip(),
        "zip": "",
        "city": str(order.get("customer_city") or sh.get("city") or "").strip(),
        "state": str(order.get("customer_state") or sh.get("state") or "").strip(),
        "country": str(order.get("customer_country") or "IN").strip(),
        "courier": str(courier).strip(),
        "payment_mode": str(pay).strip(),
        "status": str(status_raw).strip(),
        "status_date": status_date,
        "shipping_cost": "" if cost in (None, "") else str(cost),
    }


def pull(
    brand_root: Path,
    email: str,
    password: str,
    *,
    days: int = DEFAULT_DAYS,
    transport: Callable | None = None,
    today: date | None = None,
) -> dict:
    """Pull read-only Shiprocket orders for the last `days` days, strip PII, and merge into inputs/shipments.csv."""
    root = Path(brand_root)
    call = transport or _http_json
    token = authenticate(email, password, transport=call)
    hdrs = {"Authorization": f"Bearer {token}"}
    since = (today or date.today()) - timedelta(days=max(1, int(days)))
    since_str = since.isoformat()

    raw_rows: list[dict] = []
    pages_read = 0
    for page in range(1, MAX_PAGES + 1):
        qs = urllib.parse.urlencode({
            "per_page": PER_PAGE,
            "page": page,
            "filter_by": "created_at",
            "from": since_str,
        })
        res = call("GET", f"{BASE_URL}/orders?{qs}", hdrs, None)
        items = (res or {}).get("data") or []
        if not isinstance(items, list) or not items:
            break
        pages_read += 1
        for o in items:
            row = _extract_row(o)
            if row is not None:
                raw_rows.append(row)
        meta = (res or {}).get("meta") or {}
        pag = meta.get("pagination") if isinstance(meta, dict) else None
        if isinstance(pag, dict):
            total_pages = int(pag.get("total_pages") or 1)
            if page >= total_pages:
                break
        elif len(items) < PER_PAGE:
            break

    dest = root / "inputs" / "shipments.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    new_df = shipping.clean(pd.DataFrame(raw_rows)) if raw_rows else pd.DataFrame(columns=shipping.CONTRACT)
    if dest.exists():
        try:
            old_df = shipping.clean(pd.read_csv(dest, dtype=str))
            merged = shipping.clean(pd.concat([old_df, new_df], ignore_index=True))
        except Exception:
            merged = new_df
    else:
        merged = new_df
    if not merged.empty or not dest.exists():
        merged.to_csv(dest, index=False)
    return {
        "provider": "shiprocket",
        "pages": pages_read,
        "pulled": len(new_df),
        "total_rows": len(merged),
        "since": since_str,
        "file": "inputs/shipments.csv",
    }
