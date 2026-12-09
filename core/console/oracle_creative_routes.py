"""Console routes for the Oracle's New creative and Concepts tabs (PRD 19, section 9 tabs 2 and 3; core/oracle/creative.py).

Routes:
  POST /api/desk/oracle/creative            forecast a new creative (viewer): {files? | ad_like?, campaign_id? |
                                            new_campaign, daily_budget, from, to, optimizations}
  GET  /api/desk/oracle/concepts            prospecting concepts ranked by predicted ROAS (?n=8)
  POST /api/desk/oracle/concepts/generate   {concept_id, kind: script|image|ugc} (owner). Saves files or a draft video
                                            job; nothing is published, launched or spent.
  GET  /api/desk/oracle/coldstart           the cached new-creative backtest (?refresh=1 runs it again)
  GET  /api/desk/oracle/concepts/file       a saved sample image (?path= from a generate answer; bytes)

For a person who may not see money, every answer goes through access.scrub (profit, margin, POAS and break-even
keys are taken out at any depth).
"""

from __future__ import annotations

from pathlib import Path

from core.console import access
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.oracle import creative


def _bool(v) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def _hide(data, ctx: dict):
    return access.scrub(data) if (ctx or {}).get("nomoney") else data


def _num(v, name: str) -> float:
    try:
        x = float(v or 0)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if x < 0 or x != x:
        raise ValueError(f"{name} must be zero or more")
    return x


@route_post("desk/oracle/creative", role="viewer")
def post_creative(root: Path, body: dict, ctx: dict) -> dict:
    b = body or {}
    files = b.get("files")
    ad_like = b.get("ad_like")
    if files is not None and not isinstance(files, list):
        raise ValueError("files must be a list")
    if ad_like is not None and not isinstance(ad_like, dict):
        raise ValueError("ad_like must be an object")
    opts = b.get("optimizations")
    if opts is not None and not isinstance(opts, dict):
        raise ValueError("optimizations must be an object")
    res = creative.forecast_creative(
        root, ad_like=ad_like, files=files or None, campaign_id=(str(b["campaign_id"]) if b.get("campaign_id") else None),
        new_campaign=bool(b.get("new_campaign")), daily_budget=_num(b.get("daily_budget"), "daily_budget"),
        start=b.get("from") or b.get("start") or None, end=b.get("to") or b.get("end") or None, optimizations=opts)
    return _hide(res, ctx)


@route_get("desk/oracle/concepts")
def get_concepts(root: Path, q: dict, ctx: dict) -> dict:
    try:
        n = max(1, min(int(q.get("n") or 8), 30))
    except (TypeError, ValueError):
        n = 8
    return _hide(creative.concepts(root, n=n), ctx)


get_concepts.nocache = True


@route_post("desk/oracle/concepts/generate", role="owner", write=True)
def post_generate(root: Path, body: dict, ctx: dict) -> dict:
    b = body or {}
    return _hide(creative.generate(root, str(b.get("concept_id") or ""), str(b.get("kind") or "")), ctx)


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


@route_get("desk/oracle/concepts/file")
def get_concept_file(root: Path, q: dict, ctx: dict):
    """Only images under outputs/oracle/concepts, never any other file."""
    base = (Path(root) / "outputs" / "oracle" / "concepts").resolve()
    p = (Path(root) / str(q.get("path") or "")).resolve()
    if base not in p.parents or p.suffix.lower() not in IMAGE_TYPES or not p.is_file():
        raise ValueError("no such image")
    return (p.read_bytes(), IMAGE_TYPES[p.suffix.lower()], p.name)


@route_get("desk/oracle/coldstart")
def get_coldstart(root: Path, q: dict, ctx: dict) -> dict:
    rep = creative.coldstart_report(root, refresh=_bool(q.get("refresh")))
    rep = {k: v for k, v in rep.items() if k != "rows"}
    return _hide(rep, ctx)


get_coldstart.nocache = True
