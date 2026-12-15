"""Ad Analytics routes (PRD 21 section 2, ticket T4). Reads the warehouse only; nothing here pulls from Meta.

    GET  /api/desk/ad_analytics/creatives?from&to          one tile per creative that spent in the dates, the totals,
                                                           the brand's Ad Library link and the Combine dimensions
    GET  /api/desk/ad_analytics/creative?key&from&to       the drawer: daily trend, age x gender and placement split,
                                                           every ad on it, preview links
    GET  /api/desk/ad_analytics/combine?x&y&from&to        a heat grid of two dimensions (or why the pair can't be shown)
    GET  /api/desk/ad_analytics/explore?x&y&z&filters   Explore: the grid inside stacked filters (JSON), with layers and
                                                           the winning z value per cell when z is set
    GET  /api/desk/ad_analytics/values?dim&filters      the values one trait takes inside the filters (filter picker)
    GET  /api/desk/ad_analytics/best?dims&filters&sort&min_orders   best and worst combinations of 1-5 traits
    GET  /api/desk/ad_analytics/dims                       the dimensions and the pairs Meta can't answer, with the reason
    POST /api/desk/ad_analytics/brief {key, from?, to?, note?}   (editor) "Make a brief from this": a creative_brief card
                                                           for the creative strategist on the Agent Board

The engine is core/engine/ad_analytics.py. Answers are cached by the data version (the server's cache and the engine's own).
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import ad_analytics as aa
from core.engine import ad_explore as ax


def _q(q: dict, k: str):
    v = (q or {}).get(k)
    return str(v) if v not in (None, "") else None


@route_get("desk/ad_analytics/creatives")
def get_creatives(root: Path, q: dict, ctx: dict) -> dict:
    return aa.creatives(root, _q(q, "from"), _q(q, "to"))


@route_get("desk/ad_analytics/creative")
def get_creative(root: Path, q: dict, ctx: dict) -> dict:
    key = _q(q, "key") or _q(q, "id")
    if not key:
        raise ValueError("key is required")
    return aa.creative_detail(root, key, _q(q, "from"), _q(q, "to"))


@route_get("desk/ad_analytics/combine")
def get_combine(root: Path, q: dict, ctx: dict) -> dict:
    return aa.combine(root, _q(q, "x") or "", _q(q, "y") or "", _q(q, "from"), _q(q, "to"))


@route_get("desk/ad_analytics/explore")
def get_explore(root: Path, q: dict, ctx: dict) -> dict:
    return ax.explore(root, _q(q, "x") or "", _q(q, "y") or "", _q(q, "z"), _q(q, "filters"), _q(q, "from"), _q(q, "to"))


@route_get("desk/ad_analytics/values")
def get_values(root: Path, q: dict, ctx: dict) -> dict:
    return ax.values(root, _q(q, "dim") or "", _q(q, "filters"), _q(q, "from"), _q(q, "to"))


@route_get("desk/ad_analytics/best")
def get_best(root: Path, q: dict, ctx: dict) -> dict:
    dims = [d for d in (_q(q, "dims") or "").split(",") if d]
    try:
        mo = float(_q(q, "min_orders") or 3)
    except ValueError:
        mo = 3.0
    return ax.best(root, dims, _q(q, "filters"), _q(q, "from"), _q(q, "to"), _q(q, "sort") or "poas", mo)


@route_get("desk/ad_analytics/dims")
def get_dims(root: Path, q: dict, ctx: dict) -> dict:
    return aa.dims(root)


@route_post("desk/ad_analytics/brief", role="editor", write=True)
def post_brief(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    key = str(body.get("key") or "").strip()
    if not key:
        raise ValueError("key is required")
    return aa.post_brief(root, key, body.get("from"), body.get("to"), by=(ctx or {}).get("by") or "owner",
                         note=str(body.get("note") or ""))
