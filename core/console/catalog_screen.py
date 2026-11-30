"""Routes for the Stock screen's "Sold out but still advertised" block (core/engine/catalog_stock.py).

    GET  /api/desk/catalog-stock                     the block: sold-out products still shown, ₹ at stake, ads to sold-out
                                                     pages, products to show again, how each verdict was made
    POST /api/desk/catalog-stock/apply {action: hide | show, retailer_ids?, campaign_id?}     one ticket (owner)
    POST /api/desk/catalog-stock/auto {on}           "Do this every night by itself" (the autonomy dial, owner)
    POST /api/desk/catalog-stock/check {}            read the product pages that need it now (owner)
    POST /api/desk/catalog-stock/upload {name, data} a stock file, CSV or Excel, base64 (owner)
    POST /api/desk/catalog-stock/link {url}          a shared stock file that refreshes itself, https only (owner)
    POST /api/desk/catalog-stock/store {route, domain}   Shopify or WooCommerce stock; keys only in .env (owner)
"""

from __future__ import annotations

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import catalog_stock


def _by(ctx) -> str:
    return (ctx or {}).get("by") or "owner"


@route_get("desk/catalog-stock")
def _route_report(root, q, ctx):
    return catalog_stock.report(root)


_route_report.nocache = True


@route_post("desk/catalog-stock/apply", role="owner", write=True)
def _route_apply(root, body, ctx):
    return catalog_stock.apply(root, body, _by(ctx))


@route_post("desk/catalog-stock/auto", role="owner", write=True)
def _route_auto(root, body, ctx):
    on = (body or {}).get("on")
    if not isinstance(on, bool):
        raise ValueError("on: true or false")
    return catalog_stock.set_auto(root, on, _by(ctx))


@route_post("desk/catalog-stock/check", role="owner", write=True)
def _route_check(root, body, ctx):
    return catalog_stock.refresh_pages(root, limit=40)   # the biggest spenders first; the nightly run reads the rest


@route_post("desk/catalog-stock/upload", role="owner", write=True)
def _route_upload(root, body, ctx):
    return catalog_stock.upload(root, body)


@route_post("desk/catalog-stock/link", role="owner", write=True)
def _route_link(root, body, ctx):
    return catalog_stock.link(root, body)


@route_post("desk/catalog-stock/store", role="owner", write=True)
def _route_store(root, body, ctx):
    return catalog_stock.store(root, body)
