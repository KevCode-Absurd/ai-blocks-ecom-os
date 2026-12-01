"""Console desk routes for the Central Living Brand Brain (PRD-01).

Routes:
  GET  /api/desk/brandbrain/state
  GET  /api/desk/brandbrain/file?name=...
  POST /api/desk/brandbrain/file
  POST /api/desk/brandbrain/review
  POST /api/desk/brandbrain/learn
  POST /api/desk/brandbrain/sync_meta
  POST /api/desk/brandbrain/scrape
  POST /api/desk/brandbrain/bootstrap
  GET  /api/desk/brandbrain/asset?path=...
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import brand_brain

MIME_TYPES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
}


def _state_payload(root: Path) -> dict:
    root = Path(root)
    files = brand_brain.list_files(root)
    review = brand_brain.grounding_review(root)
    ctx = brand_brain.compile_context(root, task_kind="general", max_chars=8000)
    assets = brand_brain.sync_assets_index(root)
    return {
        "files": files,
        "diagnosis": ctx["diagnosis"],
        "avatars": ctx["avatars"],
        "assets": assets,
        "grounding_review": review,
        "brain_hash": ctx["brain_hash"],
        "metadata": {
            "brand_name": ctx["brand_name"],
            "store_url": ctx["store_url"],
            "colors": ctx["colors"],
            "hero_product": ctx["hero_product"],
            "products": ctx["products"],
            "guardrails": ctx["guardrails"],
            "voice": ctx["voice"],
            "usps": ctx["usps"],
            "key_phrases": ctx["key_phrases"],
            "competitors": ctx["competitors"],
            "winning_ads": ctx["winning_ads"],
            "recent_changes": ctx["recent_changes"],
            "summary": ctx["summary"],
            "catalog_count": ctx["products"]["catalog_count"],
            "grounded_avatars": review["avatars_grounded"],
            "total_avatars": review["avatars_total"],
            "em_dash_count": review["em_dash_count"],
        },
    }


@route_get("desk/brandbrain/state")
def get_state(root: Path, q: dict, ctx: dict) -> dict:
    return _state_payload(root)


get_state.nocache = True


@route_get("desk/brandbrain/file")
def get_file(root: Path, q: dict, ctx: dict) -> dict:
    name = str((q or {}).get("name") or "").strip()
    if not name:
        raise ValueError("Missing query parameter: name")
    return brand_brain.read_file(root, name)


get_file.nocache = True


@route_post("desk/brandbrain/file", role="editor", write=True)
def post_file(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("Missing field: name")
    if "content" not in body:
        raise ValueError("Missing field: content")
    content = str(body.get("content") or "")
    strip_em = bool(body.get("strip_em_dash", True))
    log_ch = bool(body.get("log_change", True))
    saved = brand_brain.write_file(root, name, content, auto_strip_em_dash=strip_em, log_change=log_ch)
    review = brand_brain.grounding_review(root)
    return {
        "ok": True,
        "file": saved,
        "grounding_review": review,
        "brain_hash": brand_brain.compute_brain_hash(root),
    }


@route_post("desk/brandbrain/review", role="editor", write=True)
def post_review(root: Path, body: dict, ctx: dict) -> dict:
    review = brand_brain.grounding_review(root)
    return {
        "ok": True,
        "grounding_review": review,
        "diagnosis": brand_brain.parse_diagnosis(root),
        "avatars": brand_brain.parse_avatars(root),
        "brain_hash": brand_brain.compute_brain_hash(root),
    }


@route_post("desk/brandbrain/learn", role="editor", write=True)
def post_learn(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    kind = str(body.get("kind") or "").strip().lower()
    if kind == "recent_change":
        ctype = str(body.get("type") or body.get("change_type") or "Update").strip()
        desc = str(body.get("description") or "").strip()
        res = brand_brain.log_recent_change(root, ctype, desc, entry_date=body.get("date"))
    elif kind == "learning":
        sec = str(body.get("section") or "What We Know Works").strip()
        entry = str(body.get("entry") or "").strip()
        why = str(body.get("why") or "").strip()
        res = brand_brain.append_learning(root, sec, entry, why=why, entry_date=body.get("date"))
    elif kind == "winning_ad":
        ad = body.get("ad") if isinstance(body.get("ad"), dict) else body
        res = brand_brain.record_winning_ad(root, ad)
    else:
        raise ValueError("Invalid learn kind: expected 'recent_change', 'learning', or 'winning_ad'")
    return {
        "ok": True,
        "kind": kind,
        "result": res,
        "brain_hash": brand_brain.compute_brain_hash(root),
    }


@route_post("desk/brandbrain/sync_meta", role="editor", write=True)
def post_sync_meta(root: Path, body: dict, ctx: dict) -> dict:
    res = brand_brain.sync_meta_winners(root)
    review = brand_brain.grounding_review(root)
    return {
        "ok": bool(res.get("ok", False)),
        "sync": res,
        "grounding_review": review,
        "brain_hash": brand_brain.compute_brain_hash(root),
    }


@route_post("desk/brandbrain/scrape", role="editor", write=True)
def post_scrape(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    url = str(body.get("url") or "").strip()
    if not url:
        ctx_data = brand_brain.compile_context(root, max_chars=1000)
        url = str(ctx_data.get("store_url") or "").strip()
    if not url:
        raise ValueError("Website URL is required")
    download_images = bool(body.get("download_images", True))
    max_images = int(body.get("max_images") or 80)
    res = brand_brain.import_from_website(root, url, max_images=max_images, download_images=download_images)
    review = brand_brain.grounding_review(root)
    return {
        "ok": bool(res.get("ok", False)),
        "scrape": res,
        "assets": brand_brain.sync_assets_index(root),
        "grounding_review": review,
        "brain_hash": brand_brain.compute_brain_hash(root),
    }


@route_post("desk/brandbrain/bootstrap", role="editor", write=True)
def post_bootstrap(root: Path, body: dict, ctx: dict) -> dict:
    res = brand_brain.bootstrap_from_existing(root)
    return {
        "ok": True,
        "bootstrap": res,
        "state": _state_payload(root),
    }


@route_get("desk/brandbrain/asset")
def get_asset(root: Path, q: dict, ctx: dict) -> tuple[bytes, str]:
    rel = str((q or {}).get("path") or "").strip()
    if not rel or "\x00" in rel or rel.startswith(("/", "\\")) or ":" in rel:
        raise ValueError("Invalid asset path")
    norm = rel.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError("Invalid asset path")

    assets_dir = (Path(root) / "brand_brain" / "assets").resolve()
    target = (assets_dir / "/".join(parts)).resolve()
    try:
        target.relative_to(assets_dir)
    except ValueError as exc:
        raise ValueError("Asset path escapes brand_brain/assets directory") from exc

    if not target.is_file():
        raise ValueError(f"Asset not found: {rel}")

    ext = target.suffix.lower()
    if ext not in brand_brain.ASSET_EXTENSIONS:
        raise ValueError(f"Unsupported asset extension: {ext}")

    mime = MIME_TYPES.get(ext) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return target.read_bytes(), mime


get_asset.nocache = True
