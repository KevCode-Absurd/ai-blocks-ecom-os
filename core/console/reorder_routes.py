"""Stock & reorder routes (founder mode, ticket T9.8): the forecast, when to order or start making more, how many, the
cash it needs, and where the stock sits. The engine is core/engine/reorder.py.

    GET  /api/desk/reorder/plan              the plan (founder-mode brands only)
    GET  /api/desk/reorder/export.csv        the purchase list for the supplier (CSV)
    POST /api/desk/reorder/settings          (owner) lead times, MOQ, case packs, service level, cover days, sale periods
    POST /api/desk/reorder/mark_ordered      (editor) record a planned purchase; it counts as incoming in the plan
    POST /api/desk/reorder/order_status      (editor) mark a recorded order received or cancelled

Read-only towards every outside system: it never places an order and never calls a supplier. The only writes are
outputs/reorder/settings.json and outputs/reorder/orders.jsonl in the brand's own folder.
"""

from __future__ import annotations

from core.console.desk_routes import get, post
from core.console.founder_routes import _off


def _gate(root, ctx) -> dict | None:
    if ctx.get("nomoney"):
        return {"enabled": False, "configured": False,
                "why": "The owner keeps costs and profit private, so the stock plan is hidden for you."}
    off = _off(root)
    if off:
        return {**off, "configured": False}
    return None


def _engine():
    from core.engine import reorder
    return reorder


@get("desk/reorder/plan")
def reorder_plan(root, q, ctx):
    g = _gate(root, ctx)
    if g:
        return g
    return {"enabled": True, **_engine().plan(root)}


reorder_plan.nocache = True   # reads the stock file, orders and its own settings: always fresh


@get("desk/reorder/export.csv")
def reorder_export(root, q, ctx):
    g = _gate(root, ctx)
    if g:
        raise ValueError(g["why"])
    return _engine().export_csv(root)


reorder_export.nocache = True


@post("desk/reorder/settings", role="owner", write=True)
def reorder_settings(root, body, ctx):
    g = _gate(root, ctx)
    if g:
        raise ValueError(g["why"])
    return _engine().save_settings(root, body or {})


@post("desk/reorder/mark_ordered", role="editor", write=True)
def reorder_mark(root, body, ctx):
    g = _gate(root, ctx)
    if g:
        raise ValueError(g["why"])
    return _engine().mark_ordered(root, body or {}, by=str(ctx.get("by") or ""))


@post("desk/reorder/order_status", role="editor", write=True)
def reorder_order_status(root, body, ctx):
    g = _gate(root, ctx)
    if g:
        raise ValueError(g["why"])
    return _engine().set_order_status(root, body or {}, by=str(ctx.get("by") or ""))


@post("desk/reorder/refresh_stock", role="editor", write=True)
def reorder_refresh_stock(root, body, ctx):
    """Read today's stock from the brand's own store (Shopify, WooCommerce or a shared sheet), read only."""
    g = _gate(root, ctx)
    if g:
        raise ValueError(g["why"])
    from core.engine import stock
    src = stock.source(root)
    if src["route"] not in stock.LIVE_ROUTES:
        raise ValueError("No store is connected for stock. Connect Shopify or WooCommerce on Sources, or keep "
                         "inputs/stock.csv.")
    return stock.pull(root)
