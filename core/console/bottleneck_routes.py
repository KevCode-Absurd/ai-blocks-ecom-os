"""Bottleneck analysis (PRD 27, core/engine/bottleneck.py).

    GET  /api/desk/bottleneck?compare=week|month|year&customers=all|new|returning
         the revenue tree, the path to the bottleneck, three causes each checked, the fix and its time
    POST /api/desk/bottleneck/track {node, hypothesis, compare, customers}   logs one fix with its check date (one at a time)
    POST /api/desk/bottleneck/stop  {}                                       ends the running fix early

Read-only on the store and the ad accounts: the only file written is outputs/bottleneck/fixes.jsonl.
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import bottleneck


@route_get("desk/bottleneck")
def get_bottleneck(root: Path, q: dict, ctx: dict) -> dict:
    q = q or {}
    return bottleneck.analyse(root, compare=str(q.get("compare") or "week"), customers=str(q.get("customers") or "all"))


get_bottleneck.nocache = True


@route_post("desk/bottleneck/track", role="editor", write=True)
def post_track(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return bottleneck.track(root, str(body.get("node") or ""), str(body.get("hypothesis") or ""),
                            compare=str(body.get("compare") or "week"), customers=str(body.get("customers") or "all"))


@route_post("desk/bottleneck/stop", role="editor", write=True)
def post_stop(root: Path, body: dict, ctx: dict) -> dict:
    return bottleneck.stop(root)
