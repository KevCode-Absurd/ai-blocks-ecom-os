"""Console desk routes for Creative Desk (PRD-02: Static Ads, 6-Stage Video Pipeline & Influencers).

Routes:
  Static:
    GET  /api/desk/creative/static/state
    POST /api/desk/creative/static/generate
    POST /api/desk/creative/static/render
    POST /api/desk/creative/static/to_launch
    GET  /api/desk/creative/media?path=...

  Grounded copy & strategy (PRD-07):
    POST /api/desk/creative/headlines              5 headline angles
    POST /api/desk/creative/video/hook_pack        opening hooks across 4 tactics
    GET  /api/desk/creative/strategic_audit        latest gap check (also in static & video state)
    POST /api/desk/creative/strategic_audit        run the gap check (Hook x Hold, diversity score, next briefs)

  Video 6-Stage Pipeline:
    GET  /api/desk/creative/video/state?project_id=...
    POST /api/desk/creative/video/create
    POST /api/desk/creative/video/stage
    POST /api/desk/creative/video/avatar_upload
    POST /api/desk/creative/video/render_clip
    POST /api/desk/creative/video/to_launch

  Influencers:
    GET  /api/desk/creative/influencers/state
    POST /api/desk/creative/influencers/discover
    POST /api/desk/creative/influencers/analyze
    POST /api/desk/creative/influencers/deal
    POST /api/desk/creative/influencers/contract
    GET  /api/desk/creative/influencers/contract?deal_id=...&format=html|md

  Google Ad Copy Studio:
    GET  /api/desk/creative/google/state
    POST /api/desk/creative/google/generate
    GET  /api/desk/creative/google/export.csv

  Media Buyer Handoff:
    POST /api/desk/creative/from_idea
"""

from __future__ import annotations

import base64
import binascii
import urllib.parse
from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import creative_desk


def _opt_int(val, default: int | None = None) -> int | None:
    if val is None or val == "":
        return default
    return int(val)


def _opt_str(val) -> str | None:
    s = str(val or "").strip()
    return s or None


def _design_levers(val) -> dict | None:
    """Keep only known lever keys with a picked value; 'auto' or empty leaves the lever free."""
    if not isinstance(val, dict):
        return None
    out = {}
    for k in creative_desk.DESIGN_LEVER_KEYS:
        v = str(val.get(k) or "").strip()
        if v and v.lower() not in ("auto", "default", "any"):
            out[k] = v[:80]
    return out or None


# ------------------------------------------------------------------ Static Ads Studio

@route_get("desk/creative/static/state")
def get_static_state(root: Path, q: dict, ctx: dict) -> dict:
    st = creative_desk.get_static_state(root)
    if "palette" not in st:
        st["palette"] = st.get("colors") or []
    return st


get_static_state.nocache = True


@route_post("desk/creative/static/generate", role="editor", write=True)
def post_static_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return creative_desk.generate_static_batch(
        root,
        mode=str(body.get("mode") or "static_sprint"),
        count=_opt_int(body.get("count"), None),
        product=str(body.get("product") or "").strip() or None,
        avatar=str(body.get("avatar") or "").strip() or None,
        angle=str(body.get("angle") or ""),
        reference_id=str(body.get("reference_id") or "").strip() or None,
        idea_payload=body.get("idea_payload") if isinstance(body.get("idea_payload"), dict) else None,
        use_ai=bool(body.get("use_ai", True)),
        platform=str(body.get("platform") or "meta"),
        design_levers=_design_levers(body.get("design_levers") or body.get("levers")),
        mutation_axis=_opt_str(body.get("mutation_axis")),
    )


@route_post("desk/creative/headlines", role="editor", write=True)
def post_headline_angles(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return creative_desk.generate_headline_angles(
        root,
        product=_opt_str(body.get("product")),
        avatar=_opt_str(body.get("avatar")),
        angle=str(body.get("angle") or ""),
    )


@route_get("desk/creative/strategic_audit")
def get_strategic_audit(root: Path, q: dict, ctx: dict) -> dict:
    latest = creative_desk._read_json(creative_desk._desk_dir(root) / "strategic_audit.json", None)
    return {"ok": True, "audit": latest}


get_strategic_audit.nocache = True


@route_post("desk/creative/strategic_audit", role="editor", write=True)
def post_strategic_audit(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return creative_desk.run_strategic_creative_audit(root, product=_opt_str(body.get("product")))


@route_post("desk/creative/static/render", role="editor", write=True)
def post_static_render(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    item_id = str(body.get("item_id") or body.get("id") or "").strip()
    if not item_id:
        raise ValueError("Missing field: item_id")
    provider = str(body.get("provider") or "auto").strip()
    return creative_desk.render_static_asset(root, item_id, provider=provider)


@route_post("desk/creative/static/to_launch", role="editor", write=True)
def post_static_to_launch(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    item_ids = body.get("item_ids") if "item_ids" in body else body.get("item_id")
    return creative_desk.send_static_to_launch(root, item_ids)


@route_get("desk/creative/media")
def get_media(root: Path, q: dict, ctx: dict) -> tuple[bytes, str]:
    rel = str((q or {}).get("path") or "").strip()
    target = creative_desk.resolve_safe_media_path(root, rel)
    return target.read_bytes(), creative_desk._media_mime(target)


get_media.nocache = True


# ------------------------------------------------------------------ Video 6-Stage Pipeline

@route_get("desk/creative/video/state")
def get_video_state(root: Path, q: dict, ctx: dict) -> dict:
    project_id = str((q or {}).get("project_id") or "").strip() or None
    return creative_desk.get_video_state(root, project_id=project_id)


get_video_state.nocache = True


@route_post("desk/creative/video/create", role="editor", write=True)
def post_video_create(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    proj = creative_desk.create_video_project(
        root,
        source_mode=str(body.get("source_mode") or "scratch"),
        title=str(body.get("title") or ""),
        product=str(body.get("product") or ""),
        avatar_name=str(body.get("avatar_name") or body.get("avatar") or ""),
        duration_sec=_opt_int(body.get("duration_sec"), 30) or 30,
        style=str(body.get("style") or "ugc"),
        raw_script=str(body.get("raw_script") or ""),
        idea_payload=body.get("idea_payload") if isinstance(body.get("idea_payload"), dict) else None,
        platform=str(body.get("platform") or "meta"),
        format_preset=_opt_str(body.get("format_preset")),
    )
    return {"ok": True, "project": proj}


@route_post("desk/creative/video/hook_pack", role="editor", write=True)
def post_video_hook_pack(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return creative_desk.generate_hook_pack(
        root,
        product=_opt_str(body.get("product")),
        avatar=_opt_str(body.get("avatar")),
        angle=str(body.get("angle") or ""),
        count=_opt_int(body.get("count"), 12) or 12,
    )


@route_post("desk/creative/video/stage", role="editor", write=True)
def post_video_stage(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    project_id = str(body.get("project_id") or body.get("id") or "").strip()
    if not project_id:
        raise ValueError("Missing field: project_id")
    stage = body.get("stage")
    if stage is None or stage == "":
        raise ValueError("Missing field: stage")
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else body
    proj = creative_desk.advance_video_stage(
        root,
        project_id,
        stage,
        payload=payload,
        use_ai=bool(body.get("use_ai", True)),
    )
    return {"ok": True, "project": proj}


@route_post("desk/creative/video/avatar_upload", role="editor", write=True)
def post_video_avatar_upload(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    filename = str(body.get("filename") or body.get("name") or "").strip()
    if not filename:
        raise ValueError("Missing field: filename")
    b64 = str(body.get("data_base64") or body.get("data") or "").strip()
    if not b64:
        raise ValueError("Missing field: data_base64")
    if "," in b64 and b64.lower().startswith("data:"):
        b64 = b64.split(",", 1)[1]
    try:
        raw_bytes = base64.b64decode(b64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid base64 image data") from exc
    display_name = str(body.get("display_name") or "").strip()
    entry = creative_desk.upload_avatar(root, filename, raw_bytes, display_name=display_name)
    return {"ok": True, "avatar": entry}


@route_post("desk/creative/video/render_clip", role="editor", write=True)
def post_video_render_clip(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    project_id = str(body.get("project_id") or body.get("id") or "").strip()
    if not project_id:
        raise ValueError("Missing field: project_id")
    beat_index = _opt_int(body.get("beat_index"), None)
    provider = str(body.get("provider") or "seedance").strip()
    return creative_desk.render_video_clip(root, project_id, beat_index=beat_index, provider=provider)


@route_post("desk/creative/video/to_launch", role="editor", write=True)
def post_video_to_launch(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    project_id = str(body.get("project_id") or body.get("id") or "").strip()
    if not project_id:
        raise ValueError("Missing field: project_id")
    return creative_desk.send_video_to_launch(root, project_id)


# ------------------------------------------------------------------ Influencers & Creator Marketing

@route_get("desk/creative/influencers/state")
def get_influencers_state(root: Path, q: dict, ctx: dict) -> dict:
    return creative_desk.get_influencers_state(root)


get_influencers_state.nocache = True


@route_post("desk/creative/influencers/discover", role="editor", write=True)
def post_influencers_discover(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return creative_desk.discover_creators(
        root,
        niche=str(body.get("niche") or ""),
        platform=str(body.get("platform") or "instagram"),
        min_followers=_opt_int(body.get("min_followers"), 5000) or 5000,
        max_followers=_opt_int(body.get("max_followers"), 250000) or 250000,
        limit=_opt_int(body.get("limit"), 10) or 10,
    )


@route_post("desk/creative/influencers/analyze", role="editor", write=True)
def post_influencers_analyze(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    handle_or_url = str(body.get("handle_or_url") or body.get("handle") or body.get("url") or "").strip()
    return creative_desk.analyze_creator_and_script(
        root,
        handle_or_url=handle_or_url,
        platform=str(body.get("platform") or "instagram"),
        sample_notes=str(body.get("sample_notes") or ""),
        product_override=str(body.get("product_override") or ""),
    )


@route_post("desk/creative/influencers/deal", role="editor", write=True)
def post_influencers_deal(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    payload = body.get("deal") if isinstance(body.get("deal"), dict) else body
    return creative_desk.upsert_deal(root, payload)


@route_post("desk/creative/influencers/contract", role="editor", write=True)
def post_influencers_contract(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    deal_id = str(body.get("deal_id") or body.get("id") or "").strip()
    if not deal_id:
        raise ValueError("Missing field: deal_id")
    res = creative_desk.generate_contract(root, deal_id)
    dl = str(body.get("download") or "").strip().lower()
    if dl in ("html", "md"):
        res["download_format"] = dl
        res["download_filename"] = res["filename_html"] if dl == "html" else res["filename_md"]
        res["download_mime"] = "text/html" if dl == "html" else "text/markdown"
        res["download_content"] = res["contract_html"] if dl == "html" else res["contract_md"]
        res["download_url"] = f"/api/desk/creative/influencers/contract?deal_id={urllib.parse.quote(deal_id)}&format={dl}"
    return res


@route_get("desk/creative/influencers/contract")
def get_influencers_contract(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    deal_id = str(q.get("deal_id") or "").strip()
    if not deal_id:
        raise ValueError("Missing query parameter: deal_id")
    fmt = str(q.get("format") or "html").strip().lower()
    if fmt not in ("html", "md"):
        raise ValueError("Invalid contract format; expected 'html' or 'md'")
    st = creative_desk.get_influencers_state(root)
    rec = next((c for c in (st.get("contracts") or []) if c.get("deal_id") == deal_id), None)
    if rec is None:
        rec = creative_desk.generate_contract(root, deal_id)
    if fmt == "md":
        return str(rec.get("contract_md") or "").encode("utf-8"), "text/markdown", str(rec.get("filename_md") or "creator-agreement.md")
    return str(rec.get("contract_html") or "").encode("utf-8"), "text/html", str(rec.get("filename_html") or "creator-agreement.html")


get_influencers_contract.nocache = True


# ------------------------------------------------------------------ Google Ad Copy Studio

@route_get("desk/creative/google/state")
def get_google_copy_state(root: Path, q: dict, ctx: dict) -> dict:
    return creative_desk.get_google_copy_state(root)


get_google_copy_state.nocache = True


@route_post("desk/creative/google/generate", role="editor", write=True)
def post_google_copy_generate(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return creative_desk.generate_google_copy_pack(
        root,
        product=str(body.get("product") or "").strip() or None,
        campaign_type=str(body.get("campaign_type") or "rsa_search"),
        intent_tier=str(body.get("intent_tier") or "tier1_transactional"),
        keywords=body.get("keywords"),
        past_headlines=body.get("past_headlines"),
        angle=str(body.get("angle") or ""),
        use_ai=bool(body.get("use_ai", True)),
    )


@route_get("desk/creative/google/export.csv")
def get_google_copy_export_csv(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    q = q or {}
    pack_id = str(q.get("pack_id") or "").strip() or None
    return creative_desk.export_google_ads_editor_csv(root, pack_id=pack_id)


get_google_copy_export_csv.nocache = True


# ------------------------------------------------------------------ Media Buyer Idea Handoff

@route_post("desk/creative/from_idea", role="editor", write=True)
def post_from_idea(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    idea = body.get("idea") if isinstance(body.get("idea"), dict) else body
    target = str(body.get("target") or "auto")
    platform = str(body.get("platform") or "").strip() or None
    return creative_desk.import_media_buyer_idea(root, idea, target=target, platform=platform)
