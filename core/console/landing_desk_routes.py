"""Console desk routes for Landing Pages, CRO & Speed Desk (PRD-04).

Routes:
  Site Speed & Codebase Optimizer:
    GET  /api/desk/lp/speed/state
    POST /api/desk/lp/speed/benchmark
    POST /api/desk/lp/speed/import
    POST /api/desk/lp/speed/scan_codebase
    POST /api/desk/lp/speed/optimize_codebase
    POST /api/desk/lp/speed/rollback

  URL Cloner & 5-Template Funnel Builder:
    GET  /api/desk/lp/builder/state
    POST /api/desk/lp/builder/clone
    POST /api/desk/lp/builder/generate
    POST /api/desk/lp/builder/section
    GET  /api/desk/lp/preview?id=...
    GET  /api/desk/lp/export?id=...&format=html|shopify

  10-Point CRO Audit, Heatmaps & A/B Tracker:
    GET  /api/desk/lp/cro/state
    POST /api/desk/lp/cro/audit
    POST /api/desk/lp/cro/heatmap_import
    POST /api/desk/lp/cro/experiments

  Site Mirror & 3-Stage CRO Evolution (PRD-07 section 3.3):
    GET  /api/desk/lp/cro/snapshots
    POST /api/desk/lp/cro/snapshot/crawl
    GET  /api/desk/lp/cro/ladder?snapshot_id=...&page_key=...
    POST /api/desk/lp/cro/ladder
    GET  /api/desk/lp/cro/snapshot/preview?snapshot_id=...&page_key=...&tweaks=a,b
    GET  /api/desk/lp/cro/snapshot/export?snapshot_id=...&page_key=...&tweaks=a,b
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import landing_desk


# ------------------------------------------------------------------ Module 1: Site Speed & Codebase Optimizer

@route_get("desk/lp/speed/state")
def get_speed_state(root: Path, q: dict, ctx: dict) -> dict:
    return landing_desk.get_speed_state(root)


get_speed_state.nocache = True


@route_post("desk/lp/speed/benchmark", role="editor", write=True)
def post_speed_benchmark(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return landing_desk.run_speed_benchmark(
        root,
        url=str(body.get("url") or "").strip(),
        strategy=str(body.get("strategy") or "mobile").strip(),
        include_gtmetrix=bool(body.get("include_gtmetrix", False)),
    )


@route_post("desk/lp/speed/import", role="editor", write=True)
def post_speed_import(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    raw = body.get("payload") if "payload" in body else (body.get("raw_json") if "raw_json" in body else body.get("json"))
    if raw is None:
        raise ValueError("Missing field: payload (Lighthouse or GTmetrix JSON)")
    source = str(body.get("source") or "lighthouse").strip()
    return landing_desk.import_lighthouse_or_gtmetrix(root, raw, source=source)


@route_post("desk/lp/speed/scan_codebase", role="editor", write=True)
def post_speed_scan_codebase(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    target_dir = str(body.get("target_dir") or body.get("dir") or "").strip()
    if not target_dir:
        raise ValueError("Missing field: target_dir")
    return landing_desk.scan_codebase(root, target_dir)


@route_post("desk/lp/speed/optimize_codebase", role="editor", write=True)
def post_speed_optimize_codebase(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    target_dir = str(body.get("target_dir") or body.get("dir") or "").strip()
    if not target_dir:
        raise ValueError("Missing field: target_dir")
    apply_flag = bool(body.get("apply", False))
    patch_ids = body.get("patch_ids") if isinstance(body.get("patch_ids"), list) else None
    return landing_desk.optimize_codebase(root, target_dir, apply=apply_flag, patch_ids=patch_ids)


@route_post("desk/lp/speed/rollback", role="editor", write=True)
def post_speed_rollback(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    run_id = str(body.get("run_id") or "").strip()
    return landing_desk.rollback_codebase(root, run_id=run_id)


# ------------------------------------------------------------------ Module 2: URL Cloner & Funnel Builder

@route_get("desk/lp/builder/state")
def get_builder_state(root: Path, q: dict, ctx: dict) -> dict:
    return landing_desk.get_builder_state(root)


get_builder_state.nocache = True


@route_post("desk/lp/builder/clone", role="editor", write=True)
def post_builder_clone(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    source_url = str(body.get("source_url") or body.get("url") or "").strip()
    if not source_url:
        raise ValueError("Missing field: source_url")
    mode = str(body.get("mode") or "standard").strip().lower()
    if mode not in ("standard", "faithful_mirror"):
        raise ValueError("mode must be 'standard' or 'faithful_mirror'")
    return landing_desk.clone_url_structure(
        root,
        source_url=source_url,
        template_hint=str(body.get("template_hint") or body.get("template_type") or "pdp").strip(),
        use_ai=bool(body.get("use_ai", False)),
        mode=mode,
    )


@route_post("desk/lp/builder/generate", role="editor", write=True)
def post_builder_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return landing_desk.generate_funnel_page(
        root,
        template_type=str(body.get("template_type") or "pdp").strip(),
        product=str(body.get("product") or "").strip(),
        title=str(body.get("title") or "").strip(),
        goal=str(body.get("goal") or "").strip(),
        target_avatar=str(body.get("target_avatar") or "").strip(),
        use_ai=bool(body.get("use_ai", False)),
        design_variant=str(body.get("design_variant") or "B").strip(),
    )


@route_post("desk/lp/builder/section", role="editor", write=True)
def post_builder_section(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    page_id = str(body.get("page_id") or body.get("id") or "").strip()
    if not page_id:
        raise ValueError("Missing field: page_id")
    action = str(body.get("action") or "edit").strip()
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else body
    return landing_desk.update_page_section(root, page_id=page_id, action=action, payload=payload)


@route_get("desk/lp/preview")
def get_lp_preview(root: Path, q: dict, ctx: dict) -> tuple[bytes, str]:
    q = q or {}
    page_id = str(q.get("id") or q.get("page_id") or "").strip()
    if not page_id:
        raise ValueError("Missing query parameter: id")
    return landing_desk.render_page_html(root, page_id), "text/html"


get_lp_preview.nocache = True


@route_get("desk/lp/export")
def get_lp_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    page_id = str(q.get("id") or q.get("page_id") or "").strip()
    if not page_id:
        raise ValueError("Missing query parameter: id")
    fmt = str(q.get("format") or q.get("fmt") or "html").strip().lower()
    return landing_desk.export_page_package(root, page_id, fmt=fmt)


get_lp_export.nocache = True


# ------------------------------------------------------------------ Module 3: 10-Point CRO Audit, Heatmaps & A/B Tracker

@route_get("desk/lp/cro/state")
def get_cro_state(root: Path, q: dict, ctx: dict) -> dict:
    return landing_desk.get_cro_state(root)


get_cro_state.nocache = True


@route_post("desk/lp/cro/audit", role="editor", write=True)
def post_cro_audit(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return landing_desk.run_cro_audit(
        root,
        url=str(body.get("url") or "").strip(),
        page_id=str(body.get("page_id") or "").strip(),
    )


@route_post("desk/lp/cro/heatmap_import", role="editor", write=True)
def post_cro_heatmap_import(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    raw = body.get("raw_payload") if "raw_payload" in body else (body.get("payload") if "payload" in body else body.get("data"))
    provider = str(body.get("provider") or "clarity").strip()
    return landing_desk.import_heatmap_data(root, raw_payload=raw, provider=provider)


@route_post("desk/lp/cro/experiments", role="editor", write=True)
def post_cro_experiments(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return landing_desk.upsert_experiment(root, body)


# ------------------------------------------------------------------ Module 4: Site Mirror & 3-Stage CRO Evolution

def _slim_snapshot(snap: dict) -> dict:
    """List view of a snapshot: no per-block anatomy, no local folder paths."""
    return {
        "snapshot_id": snap.get("snapshot_id") or "",
        "store_url": snap.get("store_url") or "",
        "domain": snap.get("domain") or "",
        "crawled_at": snap.get("crawled_at") or "",
        "pages_count": int(snap.get("pages_count") or len(snap.get("pages") or [])),
        "design_tokens": snap.get("design_tokens") or {},
        "pages": [
            {
                "page_key": p.get("page_key") or "",
                "page_type": p.get("page_type") or "",
                "url": p.get("url") or "",
                "title": p.get("title") or "",
                "sections_count": int(p.get("sections_count") or 0),
                "has_price": bool(p.get("has_price")),
                "has_trust": bool(p.get("has_trust")),
            }
            for p in (snap.get("pages") or [])
            if isinstance(p, dict)
        ],
    }


def _tweak_ids(raw) -> list[str]:
    if isinstance(raw, list):
        items = raw
    else:
        items = str(raw or "").split(",")
    return [str(t).strip() for t in items if str(t).strip()][:20]


@route_get("desk/lp/cro/snapshots")
def get_cro_snapshots(root: Path, q: dict, ctx: dict) -> dict:
    return {"ok": True, "snapshots": [_slim_snapshot(s) for s in landing_desk.list_site_snapshots(root)]}


get_cro_snapshots.nocache = True


@route_post("desk/lp/cro/snapshot/crawl", role="editor", write=True)
def post_cro_snapshot_crawl(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    try:
        max_pages = int(body.get("max_pages") or 8)
    except (TypeError, ValueError):
        raise ValueError("max_pages must be a whole number") from None
    snap = landing_desk.crawl_site_snapshot(
        root,
        store_url=str(body.get("store_url") or body.get("url") or "").strip(),
        max_pages=max_pages,
    )
    return {
        "ok": True,
        "snapshot": _slim_snapshot(snap),
        "snapshots": [_slim_snapshot(s) for s in landing_desk.list_site_snapshots(root)],
    }


@route_get("desk/lp/cro/ladder")
def get_cro_ladder(root: Path, q: dict, ctx: dict) -> dict:
    q = q or {}
    sid = str(q.get("snapshot_id") or "").strip()
    if not sid:
        raise ValueError("Missing query parameter: snapshot_id")
    ladder = landing_desk.load_cro_evolution_ladder(root, sid, str(q.get("page_key") or "homepage").strip())
    return {"ok": True, "ladder": ladder}


get_cro_ladder.nocache = True


@route_post("desk/lp/cro/ladder", role="editor", write=True)
def post_cro_ladder(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    ladder = landing_desk.build_cro_evolution_ladder(
        root,
        snapshot_id=str(body.get("snapshot_id") or "").strip(),
        page_key=str(body.get("page_key") or "homepage").strip(),
    )
    return {"ok": True, "ladder": ladder}


@route_get("desk/lp/cro/snapshot/preview")
def get_cro_snapshot_preview(root: Path, q: dict, ctx: dict) -> tuple[bytes, str]:
    """Captured page as HTML for an iframe: no tweaks = Before, tweaks=a,b = After (scripts never run)."""
    q = q or {}
    sid = str(q.get("snapshot_id") or q.get("id") or "").strip()
    if not sid:
        raise ValueError("Missing query parameter: snapshot_id")
    html_bytes = landing_desk.render_snapshot_preview(
        root,
        sid,
        page_key=str(q.get("page_key") or "homepage").strip(),
        tweak_ids=_tweak_ids(q.get("tweaks") or q.get("tweak_ids")),
    )
    return html_bytes, "text/html"


get_cro_snapshot_preview.nocache = True


@route_get("desk/lp/cro/snapshot/export")
def get_cro_snapshot_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    sid = str(q.get("snapshot_id") or q.get("id") or "").strip()
    if not sid:
        raise ValueError("Missing query parameter: snapshot_id")
    return landing_desk.export_snapshot_liquid_patch(
        root,
        sid,
        page_key=str(q.get("page_key") or "homepage").strip(),
        tweak_ids=_tweak_ids(q.get("tweaks") or q.get("tweak_ids")),
    )


get_cro_snapshot_export.nocache = True
