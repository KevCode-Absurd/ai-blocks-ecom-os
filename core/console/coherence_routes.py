"""Console desk routes for Coherence v2 (PRD 21, T8) and the shared scraper layer (T7).

Coherence:
  GET  /api/desk/coherence/state      Baseline status, last check, flags with quotes, legacy flags. Read only: opening
                                      the screen never runs a check or fetches a page.
  GET  /api/desk/coherence/summary    Fast cross-desk summary for Copilot & desk header badges
  POST /api/desk/coherence/check      Check now: {scope: auto|baseline|new, creative_ids?, max_units?, wait?}.
                                      Runs in the background unless wait is true.
  POST /api/desk/coherence/run        Older name for check (scope auto)
  POST /api/desk/coherence/resolve    {flag_id, note}
  POST /api/desk/coherence/dismiss    {flag_id, reason}  (a reason is required)
  POST /api/desk/coherence/settings   {engine: auto|claude|gemini, claude_model?, gemini_model?}
  POST /api/desk/coherence/event      Record a cross-desk event to loop_events.jsonl

Scraper layer (used by Influencers and by Coherence to read landing pages):
  GET  /api/desk/scrapers/state       Provider, readiness, keys present (never values), recent runs and credits
  POST /api/desk/scrapers/save        {provider: firecrawl|apify|mcp, max_pages_per_run?, mcp_tool_prefix?}
"""

from __future__ import annotations

from pathlib import Path

from core.connect import scrapers
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import coherence


@route_get("desk/coherence/state")
def get_coherence_state(root: Path, q: dict, ctx: dict) -> dict:
    return coherence.get_coherence_state(root)


get_coherence_state.nocache = True


@route_get("desk/coherence/summary")
def get_coherence_summary(root: Path, q: dict, ctx: dict) -> dict:
    return coherence.cross_desk_summary(root)


# Short cache (12 s, serve.py SHORT): it reads creative, SEO and retention desk files outside the cache's data version,
# and desk jobs finish in the background, so a long cache could show an old badge. 12 s still covers the first screen,
# hover prefetch and the badge refresh. Every console write clears it.
get_coherence_summary.short = True


def _start_check(root: Path, body: dict) -> dict:
    body = body or {}
    scope = str(body.get("scope") or "auto").strip().lower()
    if scope not in ("auto", "baseline", "new"):
        raise ValueError("scope must be auto, baseline or new")
    ids = [str(x) for x in (body.get("creative_ids") or []) if str(x).strip()] if isinstance(body.get("creative_ids"), list) else []
    if scope == "new" and not ids:
        raise ValueError("Give creative_ids to check new creatives")
    max_units = body.get("max_units")
    kw: dict = {"scope": scope, "creative_ids": ids or None,
                "max_units": int(max_units) if str(max_units or "").isdigit() and int(max_units) > 0 else None}
    if body.get("wait"):
        res = coherence.run_check(root, **kw)
        return {"ok": True, "started": False, "result": res, "state": coherence.get_coherence_state(root)}
    return coherence.start_job(root, **kw)


@route_post("desk/coherence/check", role="editor", write=True)
def post_coherence_check(root: Path, body: dict, ctx: dict) -> dict:
    return _start_check(root, body)


@route_post("desk/coherence/run", role="editor", write=True)
def post_coherence_run(root: Path, body: dict, ctx: dict) -> dict:
    return _start_check(root, {**(body or {}), "scope": "auto"})


@route_post("desk/coherence/resolve", role="editor", write=True)
def post_coherence_resolve(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    fid = str(body.get("flag_id") or body.get("mismatch_id") or body.get("id") or "").strip()
    if not fid:
        raise ValueError("Missing field: flag_id")
    by = str((ctx or {}).get("by") or body.get("resolved_by") or "owner").strip()
    return coherence.resolve_flag(root, fid, note=str(body.get("note") or "").strip(), by=by)


@route_post("desk/coherence/dismiss", role="editor", write=True)
def post_coherence_dismiss(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    fid = str(body.get("flag_id") or body.get("id") or "").strip()
    if not fid:
        raise ValueError("Missing field: flag_id")
    by = str((ctx or {}).get("by") or "owner").strip()
    return coherence.dismiss_flag(root, fid, reason=str(body.get("reason") or "").strip(), by=by)


@route_post("desk/coherence/settings", role="owner", write=True)
def post_coherence_settings(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    coherence.save_coherence_settings(root, engine=body.get("engine"), claude_model=body.get("claude_model"),
                                      gemini_model=body.get("gemini_model"))
    return {"ok": True, "engine": coherence.engine_status(root)}


@route_post("desk/coherence/event", role="editor", write=True)
def post_coherence_event(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    event_type = str(body.get("event_type") or "cross_desk_sync").strip()
    source_desk = str(body.get("source_desk") or "coherence").strip()
    target_desk = str(body.get("target_desk") or "brand_brain").strip()
    summary = str(body.get("summary") or "").strip()
    if not summary:
        raise ValueError("Missing field: summary")
    details = body.get("details") if isinstance(body.get("details"), dict) else None
    ev = coherence.record_cross_desk_event(
        root,
        event_type=event_type,
        source_desk=source_desk,
        target_desk=target_desk,
        summary=summary,
        details=details,
    )
    return {"ok": True, "event": ev, "loop_events": coherence.list_loop_events(root, limit=40)}


# ------------------------------------------------------------------ scraper layer (shared by Influencers and Coherence)

@route_get("desk/scrapers/state")
def get_scrapers_state(root: Path, q: dict, ctx: dict) -> dict:
    return scrapers.status(root)


get_scrapers_state.nocache = True


@route_post("desk/scrapers/save", role="owner", write=True)
def post_scrapers_save(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    mp = body.get("max_pages_per_run")
    return scrapers.save_settings(
        root,
        provider=body.get("provider"),
        max_pages_per_run=int(mp) if mp not in (None, "") else None,
        mcp_tool_prefix=body.get("mcp_tool_prefix") or None,
        by=str((ctx or {}).get("by") or "owner"),
    )
