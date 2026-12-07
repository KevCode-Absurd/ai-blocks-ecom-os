"""Console desk routes for Cross-Domain Coherence & Closed-Loop Intelligence Bus (PRD-05).

Routes:
  GET  /api/desk/coherence/state      Latest account coherence scorecard, mismatches & loop events
  GET  /api/desk/coherence/summary    Fast cross-desk summary for Copilot & desk header badges
  POST /api/desk/coherence/run        Run account-wide Ad <-> Targeting <-> LP coherence audit
  POST /api/desk/coherence/pair       Score an ad/targeting/LP pair on demand
  POST /api/desk/coherence/resolve    Mark a mismatch resolved & log learning to Brand Brain
  POST /api/desk/coherence/event      Record a cross-desk event to loop_events.jsonl
"""

from __future__ import annotations

import re
from pathlib import Path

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


@route_post("desk/coherence/run", role="editor", write=True)
def post_coherence_run(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    max_pairs = int(body.get("max_pairs") or 8)
    use_gemini = bool(body.get("use_gemini") or body.get("deep_gemini"))
    fetch_live = bool(body.get("fetch_live", False))
    state = coherence.run_account_coherence(
        root,
        max_pairs=max_pairs,
        use_gemini=use_gemini,
        fetch_live=fetch_live,
    )
    return {
        "ok": True,
        "state": state,
        "loop_events": coherence.list_loop_events(root, limit=40),
        "summary": coherence.cross_desk_summary(root),
    }


@route_post("desk/coherence/pair", role="editor", write=True)
def post_coherence_pair(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    ad_copy = str(body.get("ad_copy") or "").strip()
    targeting = str(body.get("targeting") or "").strip()
    if not ad_copy and not targeting:
        raise ValueError("Provide ad_copy or targeting to score coherence")

    lp_text = str(body.get("lp_text") or "").strip()
    lp_title = str(body.get("lp_title") or "").strip()
    lp_url = str(body.get("lp_url") or "").strip()
    page_id = str(body.get("page_id") or "").strip()

    if page_id and (".." in page_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}", page_id)):
        raise ValueError("page_id is not a valid id")
    if page_id and not lp_text:
        html_path = Path(root) / "outputs" / "landing_desk" / "pages" / f"{page_id}.html"
        if html_path.is_file():
            ext_title, ext_text = coherence._extract_from_html(
                html_path.read_text(encoding="utf-8", errors="replace")
            )
            lp_title = lp_title or ext_title
            lp_text = ext_text

    if lp_url and not lp_text:
        res_url, ext_title, ext_text = coherence.resolve_lp_for_pair(
            root,
            lp_url,
            ad_copy,
            fetch_live=bool(body.get("fetch_live", False)),
        )
        lp_url = res_url or lp_url
        lp_title = lp_title or ext_title
        lp_text = ext_text

    use_gemini = bool(body.get("use_gemini") or body.get("deep_gemini"))
    pair = coherence.score_pair(
        root,
        ad_copy=ad_copy,
        targeting=targeting,
        lp_text=lp_text,
        lp_title=lp_title,
        lp_url=lp_url,
        ad_name=str(body.get("ad_name") or "On-Demand Check").strip(),
        campaign_name=str(body.get("campaign_name") or "Pair Checker").strip(),
        use_gemini=use_gemini,
    )
    return {"ok": True, "pair": pair}


@route_post("desk/coherence/resolve", role="editor", write=True)
def post_coherence_resolve(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    mismatch_id = str(body.get("mismatch_id") or body.get("id") or "").strip()
    if not mismatch_id:
        raise ValueError("Missing field: mismatch_id")
    note = str(body.get("note") or "").strip()
    resolved_by = str(body.get("resolved_by") or (ctx or {}).get("by") or "owner").strip()
    return coherence.resolve_mismatch(root, mismatch_id, note=note, resolved_by=resolved_by)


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
