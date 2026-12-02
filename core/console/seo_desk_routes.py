"""Console desk routes for SEO / AEO / GEO & Content Desk (PRD-03, Frontshelf-aligned).

Routes:
  AEO / GEO Visibility & Outreach:
    GET  /api/desk/seo/geo/state
    POST /api/desk/seo/geo/plan_queries
    POST /api/desk/seo/geo/run
    POST /api/desk/seo/geo/inspect
    POST /api/desk/seo/geo/outreach
    POST /api/desk/seo/geo/wrong_fact
    POST /api/desk/seo/geo/referrals
    GET  /api/desk/seo/geo/export?format=json|csv|md

  Technical SEO, AI-Crawler & llms.txt Audit:
    GET  /api/desk/seo/audit/state
    POST /api/desk/seo/audit/run
    GET  /api/desk/seo/audit/llms_txt[?download=1]

  Content, Comparison & Interactive Free-Tool Studio:
    GET  /api/desk/seo/content/state
    POST /api/desk/seo/content/generate
    POST /api/desk/seo/content/save
    GET  /api/desk/seo/content/export?asset_id=...&format=html|md|shopify_json
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import seo_desk


def _opt_int(val, default: int | None = None) -> int | None:
    if val is None or val == "":
        return default
    return int(val)


def _opt_float(val, default: float | None = None) -> float | None:
    if val is None or val == "":
        return default
    return float(val)


# ------------------------------------------------------------------ Module 1: AEO / GEO

@route_get("desk/seo/geo/state")
def get_geo_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_desk.get_geo_state(root)


get_geo_state.nocache = True


@route_post("desk/seo/geo/plan_queries", role="editor", write=True)
def post_geo_plan_queries(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    action = str(body.get("action") or "").strip().lower()
    if action in ("add", "edit", "toggle", "delete"):
        return seo_desk.upsert_geo_prompts(
            root,
            action=action,
            prompt_id=str(body.get("prompt_id") or body.get("id") or "").strip() or None,
            stage=str(body.get("stage") or "tof_exploration").strip(),
            query=str(body.get("query") or ""),
            enabled=body.get("enabled") if "enabled" in body else True,
        )
    count_per_stage = _opt_int(body.get("count_per_stage"), 4) or 4
    preserve_custom = bool(body.get("preserve_custom", True))
    return seo_desk.plan_buyer_queries(root, count_per_stage=count_per_stage, preserve_custom=preserve_custom)


@route_post("desk/seo/geo/run", role="editor", write=True)
def post_geo_run(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    engines = body.get("engines")
    if isinstance(engines, str):
        engines = [x.strip() for x in engines.split(",") if x.strip()]
    query_ids = body.get("query_ids") if isinstance(body.get("query_ids"), list) else None
    max_calls = _opt_int(body.get("max_calls"), 30) or 30
    budget_usd = _opt_float(body.get("budget_usd"), 2.0)
    if budget_usd is None:
        budget_usd = 2.0
    return seo_desk.run_geo_visibility(
        root,
        engines=tuple(engines) if engines else ("openai", "gemini", "claude"),
        query_ids=query_ids,
        max_calls=max_calls,
        budget_usd=budget_usd,
    )


@route_post("desk/seo/geo/inspect", role="editor", write=True)
def post_geo_inspect(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    url = str(body.get("url") or "").strip()
    if not url:
        raise ValueError("Missing field: url")
    return seo_desk.inspect_citation_url(root, url)


@route_post("desk/seo/geo/outreach", role="editor", write=True)
def post_geo_outreach(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    if body.get("wrong_fact_id"):
        return seo_desk.resolve_wrong_fact(
            root,
            str(body["wrong_fact_id"]).strip(),
            status=str(body.get("status") or "resolved").strip(),
        )
    url = str(body.get("url") or body.get("canonical_url") or "").strip()
    if not url:
        raise ValueError("Missing field: url")
    prepare_pitch = bool(body.get("prepare_pitch", True))
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else {}
    # Also accept flat fields for convenience
    for k in ("status", "kind", "contact_name", "contact_email", "subject", "body", "notes", "title", "force_regenerate"):
        if k in body and k not in patch:
            patch[k] = body[k]
    return seo_desk.upsert_outreach_draft(root, url, prepare_pitch=prepare_pitch, patch=patch)


@route_post("desk/seo/geo/wrong_fact", role="editor", write=True)
def post_geo_wrong_fact(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    wf_id = str(body.get("id") or body.get("wrong_fact_id") or "").strip()
    if not wf_id:
        raise ValueError("Missing field: id")
    status = str(body.get("status") or "resolved").strip()
    return seo_desk.resolve_wrong_fact(root, wf_id, status=status)


@route_post("desk/seo/geo/referrals", role="editor", write=True)
def post_geo_referrals(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    if isinstance(body.get("csv"), str) and body["csv"].strip():
        return seo_desk.record_telemetry_snapshot(root, body)
    return seo_desk.record_telemetry_snapshot(root, body)


@route_get("desk/seo/geo/export")
def get_geo_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    fmt = str(q.get("format") or q.get("fmt") or "json").strip().lower()
    return seo_desk.export_geo_pack(root, fmt=fmt)


get_geo_export.nocache = True


# ------------------------------------------------------------------ Module 2: Technical SEO & llms.txt Audit

@route_get("desk/seo/audit/state")
def get_audit_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_desk.get_audit_state(root)


get_audit_state.nocache = True


@route_post("desk/seo/audit/run", role="editor", write=True)
def post_audit_run(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    base_url = str(body.get("base_url") or body.get("url") or "").strip()
    max_pages = _opt_int(body.get("max_pages"), 15) or 15
    extra_urls = body.get("extra_urls") if isinstance(body.get("extra_urls"), list) else None
    return seo_desk.run_seo_audit(root, base_url=base_url, max_pages=max_pages, extra_urls=extra_urls)


@route_get("desk/seo/audit/llms_txt")
def get_audit_llms_txt(root: Path, q: dict, ctx: dict):
    q = q or {}
    txt = seo_desk.generate_llms_txt(root)
    raw = txt.encode("utf-8")
    dl = str(q.get("download") or "").strip().lower()
    if dl in ("1", "true", "yes"):
        return raw, "text/plain", "llms.txt"
    return raw, "text/plain"


get_audit_llms_txt.nocache = True


# ------------------------------------------------------------------ Module 3: Content Studio

@route_get("desk/seo/content/state")
def get_content_state(root: Path, q: dict, ctx: dict) -> dict:
    return seo_desk.get_content_state(root)


get_content_state.nocache = True


@route_post("desk/seo/content/generate", role="editor", write=True)
def post_content_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    ctype = str(body.get("content_type") or body.get("type") or "blog_post").strip()
    return seo_desk.generate_content_asset(
        root,
        content_type=ctype,
        topic=str(body.get("topic") or ""),
        target_keyword=str(body.get("target_keyword") or body.get("keyword") or ""),
        competitor=str(body.get("competitor") or ""),
        product=str(body.get("product") or ""),
        target_url=str(body.get("target_url") or ""),
        use_ai=bool(body.get("use_ai", False)),
    )


@route_post("desk/seo/content/save", role="editor", write=True)
def post_content_save(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    asset_id = str(body.get("asset_id") or body.get("id") or "").strip()
    if not asset_id:
        raise ValueError("Missing field: asset_id")
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else {}
    for k in ("title", "meta_title", "meta_description", "target_keyword", "answer_first_summary", "markdown", "html", "status", "slug"):
        if k in body and k not in patch:
            patch[k] = body[k]
    return seo_desk.save_content_asset(root, asset_id, patch)


@route_get("desk/seo/content/export")
def get_content_export(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    asset_id = str(q.get("asset_id") or q.get("id") or "").strip()
    if not asset_id:
        raise ValueError("Missing query parameter: asset_id")
    fmt = str(q.get("format") or q.get("fmt") or "html").strip().lower()
    return seo_desk.export_content_asset(root, asset_id, fmt=fmt)


get_content_export.nocache = True
