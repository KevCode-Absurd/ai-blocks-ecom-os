"""Channels mix screen (GET /api/mix): blended MER, spend by channel, Meta claimed vs the store's real orders, the
over-claim ratio and its flag, and the setup steps of every spend and store source. Read only.

The numbers come from core/engine/blended.py; the setup steps from core/connect/ad_channels.setup and
core/connect/store_api.setup_status. Key values never leave the server: .env slots are named as set or not set.
"""

from __future__ import annotations

from pathlib import Path

from core.connect import ad_channels, connections, store_api
from core.engine import blended as bl

# channels the screen always lists, so an owner sees what is not connected yet
KNOWN = ["meta", "google_ads", "tiktok", "snap", "affiliate", "influencer"]


def _sources(root: Path, b: dict) -> list[dict]:
    conn = connections.load(root)
    out = [{"id": "meta", "label": "Meta", "kind": "spend", "connected": True,
            "route": "Meta connector in Claude" if conn["meta"]["route"] == "mcp" else "Read-only token",
            "note": "Spend and what Meta says it brought, from the daily Meta pull. Set up on the Sources screen.", "steps": []}]
    for s in ad_channels.setup(root):
        out.append(s)
    st = store_api.setup_status(root, conn)
    w30 = (b.get("windows") or {}).get("30") or {}
    api_route = st["route"] in store_api.SETUP
    out.append({"id": "store", "label": "Store orders", "kind": "store", "connected": bool(w30.get("store_orders")),
                "route": {"csv_drop": "Export you drop", "shopify_api": "Shopify, read-only app",
                          "woocommerce_api": "WooCommerce, read-only key"}.get(st["route"], st["route"]),
                "tagged": {"orders_with_channel": st["orders_with_channel"], "orders_from_ads": st["orders_from_ads"],
                           "utm_coverage": w30.get("utm_coverage")},
                "note": ("Your store's orders carry no UTMs or click ids yet, so Meta's claim is compared with all sales. "
                         "A Shopify or WooCommerce key adds each order's channel and landing page." if not w30.get("utm_coverage")
                         else f"{w30['utm_coverage']:.0%} of the last 30 days' orders say which channel brought them."),
                "routes": st["routes"], "in_use_api": api_route, "steps": []})
    out.append({"id": "organic", "label": "Organic and direct", "kind": "derived", "connected": True, "route": "Worked out",
                "note": "Not a source to connect: the store sales no ad channel claims, and the orders your store tags as "
                        "organic, direct or email.", "steps": []})
    return out


def _mix(b: dict) -> list[dict]:
    w30, w7 = b["windows"]["30"], b["windows"]["7"]
    rows = [{"channel": "meta", "label": "Meta", "spend_30": w30["meta_spend"], "spend_7": w7["meta_spend"], "connected": True}]
    for c in b["channels"][1:]:
        rows.append({"channel": c, "label": ad_channels.label(c), "spend_30": w30["other_spend"].get(c, 0),
                     "spend_7": w7["other_spend"].get(c, 0), "connected": True})
    have = {r["channel"] for r in rows}
    rows += [{"channel": c, "label": ad_channels.label(c), "spend_30": None, "spend_7": None, "connected": False}
             for c in KNOWN if c not in have]
    total = w30["total_spend"] or 0
    for r in rows:
        r["share_30"] = round(r["spend_30"] / total, 3) if r["connected"] and total and r["spend_30"] is not None else None
        ch = next((x for x in w30["channels"] if x["channel"] == r["channel"]), None)
        r["roas_claimed"] = w30["meta_roas_claimed"] if r["channel"] == "meta" else (ch or {}).get("roas_claimed")
    return rows


def mix(root: Path) -> dict:
    root = Path(root)
    b = bl.blended(root)
    if not b.get("ready"):
        return {**b, "sources": _sources(root, {"windows": {}}), "spend_mix": []}
    return {**b, "spend_mix": _mix(b), "sources": _sources(root, b)}
