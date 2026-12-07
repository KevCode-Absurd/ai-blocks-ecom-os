"""Console desk routes for the Central Living Brand Brain (PRD-01) & Grounding (T8.3).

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

  Grounding & Knowledge RAG (T8.3):
  GET  /api/desk/brand-brain/grounding
  GET  /api/desk/brand-brain/reference-scripts
  POST /api/desk/brand-brain/reference-scripts
  POST /api/desk/brand-brain/lint-copy
  GET  /api/desk/knowledge/search
  GET  /api/desk/knowledge/summary
"""

from __future__ import annotations

import importlib
import inspect
import mimetypes
from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import brand_brain, brand_grounding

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


# ------------------------------------------------------------------ Grounding Corpus, Copy QA & Knowledge RAG (T8.3)

@route_get("desk/brand-brain/grounding")
def get_grounding(root: Path, q: dict, ctx: dict) -> dict:
    q = q or {}
    product_name = str(q.get("product_name") or q.get("product") or "").strip() or None
    avatar_name = str(q.get("avatar_name") or q.get("avatar") or "").strip() or None
    return brand_grounding.build_grounding_packet(
        root,
        product_name=product_name,
        avatar_name=avatar_name,
    )


get_grounding.nocache = True


@route_get("desk/brand-brain/reference-scripts")
def get_reference_scripts(root: Path, q: dict, ctx: dict) -> dict:
    return {"items": brand_grounding.list_reference_scripts(root)}


get_reference_scripts.nocache = True


@route_post("desk/brand-brain/reference-scripts", role="editor", write=True)
def post_reference_script(root: Path, body: dict, ctx: dict) -> dict:
    return brand_grounding.upsert_reference_script(root, body or {})


@route_post("desk/brand-brain/lint-copy", role="viewer")
def post_lint_copy(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    text = str(body.get("text") if "text" in body else (body.get("copy") or ""))
    use_grounding = body.get("use_grounding", True)
    grounding = body.get("grounding") if isinstance(body.get("grounding"), dict) else None
    if grounding is None and use_grounding:
        product_name = str(body.get("product_name") or body.get("product") or "").strip() or None
        avatar_name = str(body.get("avatar_name") or body.get("avatar") or "").strip() or None
        grounding = brand_grounding.build_grounding_packet(
            root,
            product_name=product_name,
            avatar_name=avatar_name,
        )
    if bool(body.get("clean", False)):
        cleaned_text, report = brand_grounding.clean_slop_copy(text, grounding=grounding)
        return {
            **report,
            "ok": True,
            "cleaned": True,
            "cleaned_text": cleaned_text,
        }
    report = brand_grounding.lint_copy_quality(text, grounding=grounding)
    return {
        **report,
        "ok": True,
        "cleaned": False,
    }


def _normalize_desk_arg(raw_desk: str | None, desk_rag_mod) -> str:
    d = str(raw_desk or "all").strip().lower() or "all"
    aliases = {
        "cro": "landing_cro",
        "landing": "landing_cro",
        "lp": "landing_cro",
        "seo": "seo_aeo",
        "aeo": "seo_aeo",
        "google": "google_ads",
        "ads": "meta",
    }
    d = aliases.get(d, d)
    known = getattr(desk_rag_mod, "DESK_DOMAINS", None)
    if isinstance(known, dict) and d not in known:
        return "all"
    return d


def _call_rag_fn(
    fn,
    root: Path,
    *,
    desk: str = "all",
    query: str = "",
    domain: str | None = None,
    skill: str | None = None,
    topic: str | None = None,
    k: int = 8,
):
    sig = inspect.signature(fn)
    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    cand = {
        "root": root,
        "brand_root": root,
        "desk": desk,
        "query": query,
        "q": query,
        "domain": domain,
        "domains": [domain] if domain else None,
        "skill": skill,
        "topic": topic,
        "k": k,
        "limit": k,
    }
    kw = {}
    pos = []
    p_list = list(params.values())
    if p_list and p_list[0].kind == inspect.Parameter.POSITIONAL_ONLY:
        for p in p_list:
            if p.kind == inspect.Parameter.POSITIONAL_ONLY and p.name in cand:
                pos.append(cand[p.name])
    else:
        for name, val in cand.items():
            if name in params and (val is not None or name in ("root", "desk", "query")):
                kw[name] = val
        if accepts_var_kw:
            if "root" not in kw and "brand_root" not in kw:
                kw["root"] = root
            if "desk" not in kw:
                kw["desk"] = desk
            if "query" not in kw and "q" not in kw:
                kw["query"] = query
            if domain is not None and "domain" not in kw and "domains" not in kw:
                kw["domain"] = domain
            if skill is not None and "skill" not in kw:
                kw["skill"] = skill
            if topic is not None and "topic" not in kw:
                kw["topic"] = topic
            if "k" not in kw and "limit" not in kw:
                kw["k"] = k
    return fn(*pos, **kw)


@route_get("desk/knowledge/search")
def get_knowledge_search(root: Path, q: dict, ctx: dict) -> dict:
    q = q or {}
    query = str(q.get("q") or q.get("query") or "").strip()
    domain = str(q.get("domain") or "").strip() or None
    desk_raw = str(q.get("desk") or domain or "all").strip()
    skill = str(q.get("skill") or "").strip() or None
    topic = str(q.get("topic") or "").strip() or None
    try:
        k = max(1, min(50, int(q.get("k") or q.get("limit") or 8)))
    except (TypeError, ValueError):
        k = 8

    try:
        desk_rag = importlib.import_module("core.knowledge.desk_rag")
        fn = getattr(desk_rag, "retrieve_for_desk", None)
        if fn is None:
            return {"ok": False, "available": False, "cards": [], "query": brand_brain.strip_em_dashes(query)}
        desk = _normalize_desk_arg(desk_raw, desk_rag)
        res = _call_rag_fn(fn, root, desk=desk, query=query, domain=domain, skill=skill, topic=topic, k=k)
    except Exception:
        return {"ok": False, "available": False, "cards": [], "query": brand_brain.strip_em_dashes(query)}

    if isinstance(res, list):
        cards = res
        payload = {"ok": True, "available": True, "query": query, "cards": cards, "total": len(cards)}
    elif isinstance(res, dict):
        cards = res.get("cards") if isinstance(res.get("cards"), list) else (res.get("items") if isinstance(res.get("items"), list) else [])
        payload = {"ok": bool(res.get("ok", True)), "available": True, "query": query, **res, "cards": cards, "total": len(cards)}
    else:
        payload = {"ok": False, "available": False, "cards": [], "query": query}
    return brand_grounding._clean_obj(payload)


get_knowledge_search.nocache = True


@route_get("desk/knowledge/summary")
def get_knowledge_summary(root: Path, q: dict, ctx: dict) -> dict:
    try:
        desk_rag = importlib.import_module("core.knowledge.desk_rag")
        fn = getattr(desk_rag, "library_summary", None)
        if fn is None:
            return {"ok": False, "available": False, "domains": {}, "total_cards": 0}
        sig = inspect.signature(fn)
        params = sig.parameters
        if "root" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            res = fn(root=root)
        elif "brand_root" in params:
            res = fn(brand_root=root)
        elif any(p.default is inspect.Parameter.empty and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD) for p in params.values()):
            res = fn(root)
        else:
            res = fn()
    except Exception:
        return {"ok": False, "available": False, "domains": {}, "total_cards": 0}

    if isinstance(res, dict):
        payload = {"ok": bool(res.get("ok", True)), "available": True, **res}
        return brand_grounding._clean_obj(payload)
    return {"ok": False, "available": False, "domains": {}, "total_cards": 0}


get_knowledge_summary.nocache = True
