"""Upload & Pre-Launch Creative Simulator — With vs Without Account Optimizations (PRD 15).

Pipeline:
1. Creative Ingestion & Vision Scan (`scan_uploaded_creative`):
   Inspects image/video dimensions & aspect ratio, calls Gemini Vision
   (`gemini-4-neon` -> `gemini-4-hydrogen` -> `gemini-flash-latest` -> `gemini-3-flash-preview`)
   with SHA-256 disk caching at `outputs/sim_v2/upload_scan_cache.json`, or runs a deterministic
   offline heuristic analyzer when `ECOMOS_AI_OFF=1`, `allow_api=False`, or offline.

2. Empirical Optimization Lift Engine (`compute_account_optimization_lifts`):
   Reads the brand's `warehouse.duckdb` strictly read-only (`<= cutoff_date`) and any saved
   playbooks to quantify conservative, empirically grounded ROAS & fatigue lifts across:
   placement/aspect routing, winning audience/demographics, campaign placement structure,
   Advantage+ Creative Enhancements OFF, and starting budget pacing.

3. Dual-Space Projection & Campaign Simulation (`simulate_upload`):
   Encodes each uploaded creative into the frozen `v_sem` space from PRD 13 (`vector_store.py`),
   projects 3D coordinates across all 3 map views (`sem`, `perf`, `joint`), retrieves historical
   lookalikes, classifies outcome buckets, simulates single-creative trajectories, and aggregates
   multi-creative batches via Meta winner-take-most spend allocation + diversity fatigue cushion.

4. Local Creative Quick-Pick (`list_sample_creatives`):
   Safely lists read-only metadata for image/video creative files in the brand's `inputs/new_creatives/`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import mimetypes
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from core.console.launch_studio import (
    GEMINI_INLINE_MIMES,
    MEDIA_EXTS,
    VID_EXTS,
    _gemini_json,
    _gemini_key,
    _image_dims,
    _mp4_dims,
)
from core.memory.warehouse import connect as wh_connect
from core.sim.vector_store import (
    BUCKETS,
    build_vector_store,
    encode_semantic_query,
    project_with_basis,
    query_neighbors,
)

VISION_MODELS = (
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-flash-latest",
    "gemini-3-flash-preview",
)
BUDGET_TIER_MULTS = (0.5, 1.0, 1.5, 2.0, 3.0)
MAX_INLINE_BYTES = 15 * 1024 * 1024
MAX_UPLOAD_FILES = 20

_SCAN_CACHE_LOCK = threading.Lock()

_FILENAME_STOPWORDS = {
    "img", "image", "photo", "pic", "video", "vid", "clip", "file", "final", "v1", "v2", "v3",
    "copy", "edit", "new", "draft", "ad", "ads", "creative", "asset", "post", "story", "reel",
    "reels", "feed", "static", "square", "portrait", "landscape", "vertical", "horizontal",
    "banner", "card", "slide", "carousel", "png", "jpg", "jpeg", "webp", "mp4", "mov", "gif",
    "1x1", "4x5", "9x16", "16x9", "hd", "4k", "1080p", "1080", "1920", "1350", "download",
    "screenshot", "whatsapp", "chatgpt", "untitled", "export", "render", "test", "review",
    "reivew", "testimonial", "ugc", "countdown", "sale", "offer", "discount", "promo",
    "bestseller", "founder", "unboxing", "closeup", "combo", "bundle", "gift", "gifting",
}


# ------------------------------------------------------------------ generic helpers

def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _safe_int(v: Any, default: int | None = None) -> int | None:
    try:
        if v is None or v == "":
            return default
        i = int(round(float(v)))
        return i if i > 0 else default
    except (TypeError, ValueError):
        return default


def _clean_str(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "null", "nat") else s


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def _aspect_from_dims(width: int | None, height: int | None, name: str = "", fmt: str = "image") -> str:
    if width and height and height > 0:
        ratio = width / float(height)
        if ratio <= 0.68:
            return "9:16"
        if ratio <= 0.88:
            return "4:5"
        if ratio <= 1.18:
            return "1:1"
        return "16:9"

    low = name.lower()
    if any(k in low for k in ("story", "stories", "reel", "reels", "9x16", "9_16", "vertical")):
        return "9:16"
    if any(k in low for k in ("4x5", "4_5", "portrait")):
        return "4:5"
    if any(k in low for k in ("16x9", "16_9", "landscape", "wide", "youtube")):
        return "16:9"
    if any(k in low for k in ("post", "feed", "square", "static", "1x1", "1_1")):
        return "1:1"
    return "9:16" if fmt == "video" else "1:1"


def _placement_for_aspect(aspect_ratio: str) -> tuple[str, str]:
    if aspect_ratio == "9:16":
        return "Reels & Stories (9:16)", "reels_stories"
    return "Feed (4:5 / 1:1)", "feeds"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _detect_dims_from_bytes(data: bytes, fmt: str) -> tuple[int | None, int | None]:
    if not data:
        return None, None
    if fmt == "video":
        return _mp4_dims(data)
    return _image_dims(data)


def _guess_mime(name: str, provided_mime: str = "", fmt: str = "image") -> str:
    m = _clean_str(provided_mime).split(";")[0].lower()
    if m and "/" in m:
        return m
    guessed, _ = mimetypes.guess_type(name)
    if guessed:
        return guessed.lower()
    ext = Path(name).suffix.lower()
    if ext in (".jpg", ".jpeg", ".jfif"):
        return "image/jpeg"
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    if ext in (".mp4", ".m4v"):
        return "video/mp4"
    if ext == ".mov":
        return "video/quicktime"
    if ext == ".webm":
        return "video/webm"
    return "video/mp4" if fmt == "video" else "image/png"


def _scan_cache_path(root: Path) -> Path:
    out_dir = root / "outputs/sim_v2"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / "upload_scan_cache.json"


def _load_scan_cache(root: Path) -> dict[str, dict[str, Any]]:
    p = _scan_cache_path(root)
    with _SCAN_CACHE_LOCK:
        if not p.exists():
            return {}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}


def _save_scan_cache_entry(root: Path, file_hash: str, entry: dict[str, Any]) -> None:
    p = _scan_cache_path(root)
    with _SCAN_CACHE_LOCK:
        cur: dict[str, Any] = {}
        if p.exists():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cur = raw
            except (OSError, ValueError):
                cur = {}
        cur[file_hash] = entry
        tmp = p.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(p)
        except OSError:
            try:
                p.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass


def _stem_tokens(name: str) -> list[str]:
    stem = Path(name).stem
    # Split camelCase then non-alphanumeric separators
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)
    toks = [t.lower() for t in re.findall(r"[a-zA-Z0-9]+", spaced)]
    return toks


# ------------------------------------------------------------------ 1. Creative Scanner

def _normalize_scan_fields(raw: dict[str, Any], *, fmt: str, model_used: str) -> dict[str, Any]:
    def _score(key: str, default: float = 6.5) -> float:
        return round(_clamp(_safe_float(raw.get(key), default), 1.0, 10.0), 2)

    def _str_list(key: str, fallback: list[str]) -> list[str]:
        val = raw.get(key)
        if isinstance(val, list):
            cleaned = [_clean_str(x) for x in val if _clean_str(x)]
            if cleaned:
                return cleaned[:5]
        return fallback

    offer_val = raw.get("offer_present")
    if isinstance(offer_val, str):
        offer_present = offer_val.strip().lower() in ("true", "yes", "1", "y")
    else:
        offer_present = bool(offer_val)

    return {
        "product_category": _clean_str(raw.get("product_category")) or "general_product",
        "angle": _clean_str(raw.get("angle")) or "product_showcase",
        "hook_type": _clean_str(raw.get("hook_type")) or "product_hero",
        "shoot_style": _clean_str(raw.get("shoot_style")) or "studio_product",
        "shot_type": _clean_str(raw.get("shot_type")) or "medium_hero",
        "setting": _clean_str(raw.get("setting")) or "clean_studio",
        "talent": _clean_str(raw.get("talent")) or "none_detected",
        "text_overlay": _clean_str(raw.get("text_overlay")) or "minimal",
        "offer_present": offer_present,
        "format": _clean_str(raw.get("format")).lower() or fmt,
        "thumb_stop_score": _score("thumb_stop_score", 6.8),
        "product_clarity_score": _score("product_clarity_score", 7.0),
        "brand_fit_score": _score("brand_fit_score", 7.0),
        "visual_summary": _clean_str(raw.get("visual_summary")) or "Visual creative asset prepared for paid social.",
        "strengths": _str_list("strengths", ["Clear focal framing for mobile feeds"]),
        "risks": _str_list("risks", ["Test against a contrasting visual hook to guard against fatigue"]),
        "suggested_headline": _clean_str(raw.get("suggested_headline")) or "Discover our latest bestseller",
        "suggested_hook": _clean_str(raw.get("suggested_hook")) or "Lead with the core visual benefit in the first second",
        "model_used": model_used,
    }


def _offline_analyze_creative(
    *,
    name: str,
    fmt: str,
    width: int | None,
    height: int | None,
    aspect_ratio: str,
    size_bytes: int,
    file_hash: str,
    primary_text: str,
    headline: str,
) -> dict[str, Any]:
    """Deterministic offline creative analyzer built from filename tokens, media headers, and copy."""
    toks = _stem_tokens(name)
    text_blob = f"{' '.join(toks)} {primary_text} {headline}".lower()

    # Infer product category purely from descriptive non-stopword tokens in the uploaded filename
    descriptive = [t for t in toks if t not in _FILENAME_STOPWORDS and not t.isdigit() and len(t) >= 3]
    product_category = descriptive[0] if descriptive else "general_product"

    has_review = any(k in text_blob for k in ("review", "reivew", "testimonial", "ugc", "rating", "customer", "feedback"))
    has_offer = any(k in text_blob for k in ("countdown", "sale", "discount", "off", "deal", "flash", "promo", "offer", "bogo", "free", "%"))
    has_gift = any(k in text_blob for k in ("gift", "gifting", "festive", "wedding", "bridal", "occasion", "party"))
    has_founder = any(k in text_blob for k in ("founder", "behind", "craft", "making", "atelier", "workshop"))
    has_bundle = any(k in text_blob for k in ("combo", "bundle", "pack", "set", "kit"))
    has_closeup = any(k in text_blob for k in ("closeup", "macro", "detail", "zoom", "zoomed"))

    if has_review:
        angle = "social_proof"
        hook_type = "social_proof_quote"
        shoot_style = "ugc_testimonial"
        text_overlay = "review_quote"
        talent = "customer_endorsement"
    elif has_offer:
        angle = "urgency_offer"
        hook_type = "countdown_urgency" if "countdown" in text_blob else "offer_callout"
        shoot_style = "graphic_promo"
        text_overlay = "offer_countdown" if "countdown" in text_blob else "promo_banner"
        talent = "none_product_focus"
    elif has_founder:
        angle = "founder_story"
        hook_type = "founder_direct_camera"
        shoot_style = "editorial_story"
        text_overlay = "subtitle_captions"
        talent = "founder_presenter"
    elif has_gift:
        angle = "gifting_occasion"
        hook_type = "occasion_lifestyle"
        shoot_style = "lifestyle_editorial"
        text_overlay = "minimal_badge"
        talent = "lifestyle_model"
    elif has_bundle:
        angle = "value_bundle"
        hook_type = "value_stack"
        shoot_style = "studio_flatlay"
        text_overlay = "value_callout"
        talent = "none_product_focus"
    else:
        angle = "product_showcase"
        hook_type = "motion_opening" if fmt == "video" else "visual_product_hero"
        shoot_style = "lifestyle_vertical" if aspect_ratio == "9:16" else "studio_product"
        text_overlay = "minimal_badge"
        talent = "model_or_hand" if aspect_ratio == "9:16" else "product_focus"

    if has_closeup:
        shot_type = "closeup_macro"
    elif aspect_ratio == "9:16":
        shot_type = "full_screen_vertical"
    elif aspect_ratio == "4:5":
        shot_type = "portrait_hero"
    elif aspect_ratio == "16:9":
        shot_type = "widescreen_frame"
    else:
        shot_type = "square_product_hero"

    setting = "graphic_layout" if shoot_style in ("graphic_promo", "ugc_testimonial") else (
        "lifestyle_ambient" if aspect_ratio == "9:16" else "clean_studio"
    )

    # Deterministic, well-calibrated quality scoring from resolution, aspect fit, and creative cues
    hash_unit = (int(file_hash[:6], 16) % 1000) / 1000.0  # [0, 1)
    jitter = (hash_unit - 0.5) * 0.50  # [-0.25, +0.25]

    min_dim = min(width or 0, height or 0)
    hi_res_bonus = 0.55 if min_dim >= 1000 else (0.25 if min_dim >= 600 else (-0.35 if min_dim > 0 else 0.0))
    mobile_bonus = 0.65 if aspect_ratio in ("9:16", "4:5") else (0.25 if aspect_ratio == "1:1" else -0.60)
    copy_bonus = 0.25 if (primary_text or headline) else 0.0

    thumb_stop = 6.6 + mobile_bonus + (0.55 if fmt == "video" else 0.0) + (0.50 if (has_review or has_offer) else 0.15) + hi_res_bonus * 0.5 + jitter
    product_clarity = 6.9 + hi_res_bonus + (0.45 if angle in ("product_showcase", "value_bundle") else 0.10) + (0.35 if has_closeup else 0.0) - jitter * 0.4
    brand_fit = 6.8 + (0.40 if aspect_ratio in ("4:5", "9:16", "1:1") else -0.35) + (0.30 if has_review or has_founder else 0.15) + copy_bonus + jitter * 0.3

    cat_label = product_category.replace("_", " ").title() if product_category != "general_product" else "Featured Collection"
    dim_txt = f"{width}x{height}" if (width and height) else "unspecified resolution"
    visual_summary = (
        f"{aspect_ratio} {fmt} creative ({dim_txt}) showcasing {cat_label.lower()} "
        f"with a {angle.replace('_', ' ')} angle and {shoot_style.replace('_', ' ')} framing."
    )

    strengths: list[str] = []
    if aspect_ratio == "9:16":
        strengths.append("Native 9:16 vertical framing maximizes full-screen Reels & Stories real estate.")
    elif aspect_ratio in ("4:5", "1:1"):
        strengths.append(f"Native {aspect_ratio} ratio fits Feed & Explore without awkward cropping.")
    if min_dim >= 1000:
        strengths.append(f"Sharp high-resolution asset ({width}x{height}) maintains product detail on mobile screens.")
    if has_review:
        strengths.append("Social proof / customer review framing lowers first-time buyer friction.")
    elif has_offer:
        strengths.append("Explicit promotional urgency gives scrollers an immediate reason to click.")
    else:
        strengths.append("Clean product-forward presentation supports clear commercial intent.")

    risks: list[str] = []
    if aspect_ratio == "16:9":
        risks.append("16:9 landscape loses vertical mobile thumb-stop; add 4:5 and 9:16 cuts.")
    elif aspect_ratio == "9:16":
        risks.append("Keep key text/product inside the center safe zone away from Reels UI chrome.")
    else:
        risks.append("Pair with a dedicated 9:16 cut before enabling Reels & Stories placements.")
    if fmt == "image" and not has_offer and not has_review:
        risks.append("Static showcase assets can fatigue faster without a clear headline hook or social proof variant.")
    if not primary_text and not headline:
        risks.append("No primary text or headline supplied yet; test 2–3 copy hooks at launch.")

    if has_review:
        suggested_headline = headline or f"See why shoppers love our {cat_label.lower()}"
        suggested_hook = "Lead with a verified buyer quote above the fold in the first glance."
    elif has_offer:
        suggested_headline = headline or f"Limited-time offer on {cat_label.lower()}"
        suggested_hook = "Anchor the deadline and value clearly while keeping product clarity high."
    else:
        suggested_headline = headline or f"Everyday standout {cat_label.lower()} crafted to last"
        suggested_hook = "Open on the sharpest product detail paired with one clear benefit line."

    return _normalize_scan_fields(
        {
            "product_category": product_category,
            "angle": angle,
            "hook_type": hook_type,
            "shoot_style": shoot_style,
            "shot_type": shot_type,
            "setting": setting,
            "talent": talent,
            "text_overlay": text_overlay,
            "offer_present": has_offer,
            "format": fmt,
            "thumb_stop_score": thumb_stop,
            "product_clarity_score": product_clarity,
            "brand_fit_score": brand_fit,
            "visual_summary": visual_summary,
            "strengths": strengths,
            "risks": risks,
            "suggested_headline": suggested_headline,
            "suggested_hook": suggested_hook,
        },
        fmt=fmt,
        model_used="offline_heuristic",
    )


def scan_uploaded_creative(
    root: str | Path,
    file_spec: dict[str, Any] | str | Path,
    *,
    allow_api: bool = True,
) -> dict[str, Any]:
    """Inspect and analyze an uploaded creative asset with Gemini Vision (cached) or offline fallback."""
    root = Path(root)
    if isinstance(file_spec, (str, Path)):
        p_in = Path(file_spec)
        spec: dict[str, Any] = {"name": p_in.name, "path": str(p_in)}
    else:
        spec = dict(file_spec or {})

    raw_path_str = _clean_str(spec.get("path"))
    file_path = Path(raw_path_str) if raw_path_str else None
    name = _clean_str(spec.get("name")) or (file_path.name if file_path else "uploaded_creative.png")
    ext = Path(name).suffix.lower() or (file_path.suffix.lower() if file_path else "")

    primary_text = _clean_str(spec.get("primary_text"))
    headline = _clean_str(spec.get("headline"))

    raw_bytes: bytes = b""
    size_bytes = 0
    file_hash = ""

    b64_str = _clean_str(spec.get("data_b64"))
    if b64_str:
        if "," in b64_str and b64_str.startswith("data:"):
            hdr, b64_body = b64_str.split(",", 1)
            if not spec.get("mime") and ":" in hdr and ";" in hdr:
                spec["mime"] = hdr.split(":", 1)[1].split(";", 1)[0]
        else:
            b64_body = b64_str
        try:
            raw_bytes = base64.b64decode(b64_body, validate=False)
            size_bytes = len(raw_bytes)
            file_hash = hashlib.sha256(raw_bytes).hexdigest()
        except Exception:
            raw_bytes = b""
    elif file_path and file_path.is_file():
        try:
            size_bytes = int(file_path.stat().st_size)
            file_hash = _sha256_file(file_path)
            if size_bytes <= MAX_INLINE_BYTES:
                raw_bytes = file_path.read_bytes()
            else:
                with file_path.open("rb") as fh:
                    raw_bytes = fh.read(262144)
        except OSError:
            raw_bytes = b""

    mime_in = _clean_str(spec.get("mime"))
    fmt = "video" if (ext in VID_EXTS or mime_in.lower().startswith("video/")) else "image"
    mime = _guess_mime(name, mime_in, fmt)
    if mime.startswith("video/"):
        fmt = "video"

    width = _safe_int(spec.get("width"))
    height = _safe_int(spec.get("height"))
    if (width is None or height is None) and raw_bytes:
        dw, dh = _detect_dims_from_bytes(raw_bytes, fmt)
        width = width or dw
        height = height or dh

    if not file_hash:
        sig = f"{name}|{mime}|{width}|{height}|{primary_text}|{headline}"
        file_hash = hashlib.sha256(sig.encode("utf-8")).hexdigest()

    aspect_ratio = _aspect_from_dims(width, height, name=name, fmt=fmt)
    recommended_placement, placement_family = _placement_for_aspect(aspect_ratio)

    scan_fields: dict[str, Any] | None = None
    scan_source = "offline_heuristic"

    online_allowed = bool(allow_api and os.environ.get("ECOMOS_AI_OFF") != "1")
    if online_allowed:
        cache = _load_scan_cache(root)
        cached = cache.get(file_hash)
        if isinstance(cached, dict) and cached.get("model_used") and cached.get("model_used") != "offline_heuristic":
            scan_fields = _normalize_scan_fields(cached, fmt=fmt, model_used=str(cached["model_used"]))
            scan_source = "cached_gemini"
        else:
            key = _gemini_key(root)
            if key and raw_bytes and size_bytes <= MAX_INLINE_BYTES and mime in GEMINI_INLINE_MIMES:
                prompt = (
                    "You are an expert ecommerce performance creative analyst. Analyze this paid-social ad creative "
                    "and return STRICT JSON with these exact keys:\n"
                    "- product_category (concise lowercase snake_case category of the product shown)\n"
                    "- angle (e.g. product_showcase, social_proof, urgency_offer, lifestyle_aspiration, problem_solution, founder_story, gifting_occasion, value_bundle)\n"
                    "- hook_type (concise snake_case hook mechanism)\n"
                    "- shoot_style (e.g. studio_product, lifestyle_editorial, ugc_testimonial, graphic_promo, flatlay, macro_detail)\n"
                    "- shot_type (e.g. closeup_macro, medium_hero, full_screen_vertical, flatlay, split_screen)\n"
                    "- setting (e.g. clean_studio, lifestyle_indoor, outdoor_natural, graphic_layout)\n"
                    "- talent (e.g. female_model, male_model, hands_only, customer_endorsement, none_product_only)\n"
                    "- text_overlay (e.g. none, minimal_badge, headline_banner, review_quote, offer_countdown, subtitle_captions)\n"
                    "- offer_present (boolean)\n"
                    "- format ('image' or 'video')\n"
                    "- thumb_stop_score (number 1.0-10.0)\n"
                    "- product_clarity_score (number 1.0-10.0)\n"
                    "- brand_fit_score (number 1.0-10.0)\n"
                    "- visual_summary (1-2 factual sentences describing what is shown)\n"
                    "- strengths (array of 2-4 concise actionable strengths)\n"
                    "- risks (array of 1-3 concise performance risks)\n"
                    "- suggested_headline (concise Meta ad headline <= 45 chars)\n"
                    "- suggested_hook (concise opening hook line)\n\n"
                    f"Asset metadata: filename={name}, format={fmt}, aspect_ratio={aspect_ratio}, "
                    f"dimensions={width or '?'}x{height or '?'}"
                    + (f", supplied_headline={headline}" if headline else "")
                    + (f", supplied_primary_text={primary_text[:280]}" if primary_text else "")
                )
                parts = [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime, "data": base64.b64encode(raw_bytes).decode("ascii")}},
                ]
                resp = _gemini_json(
                    key,
                    parts,
                    models=VISION_MODELS,
                    return_meta=True,
                    timeout=50,
                    max_tokens=1600,
                )
                if isinstance(resp, dict) and isinstance(resp.get("data"), dict):
                    model_used = _clean_str(resp.get("model")) or VISION_MODELS[0]
                    scan_fields = _normalize_scan_fields(resp["data"], fmt=fmt, model_used=model_used)
                    scan_source = "gemini"
                    _save_scan_cache_entry(root, file_hash, scan_fields)

    if scan_fields is None:
        scan_fields = _offline_analyze_creative(
            name=name,
            fmt=fmt,
            width=width,
            height=height,
            aspect_ratio=aspect_ratio,
            size_bytes=size_bytes,
            file_hash=file_hash,
            primary_text=primary_text,
            headline=headline,
        )
        scan_source = "offline_heuristic"

    result: dict[str, Any] = {
        "file_hash": file_hash,
        "name": name,
        "mime": mime,
        "size_bytes": size_bytes,
        "format": fmt,
        "width": width,
        "height": height,
        "aspect_ratio": aspect_ratio,
        "recommended_placement": recommended_placement,
        "placement_family": placement_family,
        "primary_text": primary_text,
        "headline": headline,
        "scan_source": scan_source,
        "scan": scan_fields,
    }
    # Mirror scan fields at top level for convenient access
    result.update(scan_fields)
    result["format"] = fmt
    return result


# ------------------------------------------------------------------ 2. Empirical Optimization Lifts

def _table_exists(con, name: str, schema: str = "main") -> bool:
    try:
        r = con.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE lower(table_schema) = lower(?) AND lower(table_name) = lower(?)",
            [schema, name],
        ).fetchone()
        return bool(r and r[0] > 0)
    except Exception:
        return False


def _read_playbook_text(root: Path, stems: tuple[str, ...]) -> tuple[str, str]:
    """Read first matching saved playbook/knowledge markdown file if present."""
    search_dirs = (
        root / "playbooks",
        root / "outputs/playbooks",
        root / "knowledge",
    )
    for d in search_dirs:
        if not d.is_dir():
            continue
        for stem in stems:
            for ext in (".md", ".json", ".txt"):
                p = d / f"{stem}{ext}"
                if p.is_file():
                    try:
                        return p.read_text(encoding="utf-8", errors="replace"), str(p.relative_to(root))
                    except OSError:
                        pass
    return "", ""


def compute_account_optimization_lifts(
    root: str | Path,
    store: dict[str, Any],
    scans: list[dict[str, Any]],
    daily_budget: float,
) -> dict[str, Any]:
    """Empirically derive With-Optimizations vs Without-Optimizations lift levers from warehouse + playbooks."""
    root = Path(root)
    meta = store.get("meta") or {}
    cutoff = _clean_str(meta.get("cutoff_date")) or "2099-12-31"
    baseline_roas = max(_safe_float(meta.get("baseline_roas"), 2.5), 0.25)
    be = max(_safe_float(meta.get("breakeven_roas"), 2.5), 0.25)
    n_files = max(1, len(scans))

    aspects = [s.get("aspect_ratio") or "1:1" for s in scans]
    has_916 = any(a == "9:16" for a in aspects)
    has_feed = any(a in ("4:5", "1:1") for a in aspects)
    has_169 = any(a == "16:9" for a in aspects)
    paired_aspects = has_916 and has_feed

    # Gather empirical slices from warehouse.duckdb (strictly read-only, <= cutoff_date)
    aspect_rows: list[tuple[str, int, float, float]] = []
    placement_rows: list[tuple[str, int, float, float]] = []
    aud_rows: list[tuple[str, str, str, str, int, float, float]] = []
    evn_rows: list[tuple[str, int, float, float]] = []
    enh_rows: list[tuple[str, int, float, float]] = []
    sweet_spot_daily: float = 0.0

    wh_path = root / "warehouse.duckdb"
    if wh_path.exists():
        con = wh_connect(wh_path, read_only=True)
        try:
            has_mdi = _table_exists(con, "meta_daily_insights")
            has_aud = _table_exists(con, "adset_audiences")
            has_el = _table_exists(con, "ad_elements")

            if has_mdi and has_el:
                try:
                    aspect_rows = con.execute("""
                        SELECT COALESCE(e.el_aspect_ratio, 'unknown') AS ar,
                               COUNT(DISTINCT e.ad_id) AS n_ads,
                               SUM(COALESCE(m.spend, 0.0)) AS sp,
                               SUM(COALESCE(m.purchase_value, 0.0)) AS rv
                        FROM ad_elements e
                        JOIN meta_daily_insights m ON CAST(m.entity_id AS VARCHAR) = CAST(e.ad_id AS VARCHAR)
                                                  AND m.level = 'ad'
                        WHERE CAST(m.date AS DATE) <= CAST(? AS DATE)
                          AND COALESCE(m.spend, 0.0) > 0
                          AND e.el_aspect_ratio IS NOT NULL AND TRIM(e.el_aspect_ratio) <> ''
                        GROUP BY 1
                        HAVING SUM(COALESCE(m.spend, 0.0)) > 0
                        ORDER BY sp DESC
                    """, [cutoff]).fetchall()
                except Exception:
                    aspect_rows = []

            if has_mdi and has_aud:
                try:
                    placement_rows = con.execute("""
                        SELECT COALESCE(a.placements, 'auto') AS pl,
                               COUNT(DISTINCT a.adset_id) AS n_as,
                               SUM(COALESCE(m.spend, 0.0)) AS sp,
                               SUM(COALESCE(m.purchase_value, 0.0)) AS rv
                        FROM adset_audiences a
                        JOIN meta_daily_insights m ON CAST(m.entity_id AS VARCHAR) = CAST(a.adset_id AS VARCHAR)
                                                  AND m.level = 'adset'
                        WHERE CAST(m.date AS DATE) <= CAST(? AS DATE)
                          AND COALESCE(m.spend, 0.0) > 0
                        GROUP BY 1
                        HAVING SUM(COALESCE(m.spend, 0.0)) > 0
                        ORDER BY sp DESC
                    """, [cutoff]).fetchall()
                except Exception:
                    placement_rows = []

                try:
                    aud_rows = con.execute("""
                        SELECT COALESCE(a.funnel_stage, 'TOF') AS stage,
                               COALESCE(a.audience_type, 'broad') AS atype,
                               COALESCE(a.gender_target, 'all') AS gender,
                               COALESCE(a.age_range, '18-65') AS age_r,
                               COUNT(DISTINCT a.adset_id) AS n_as,
                               SUM(COALESCE(m.spend, 0.0)) AS sp,
                               SUM(COALESCE(m.purchase_value, 0.0)) AS rv
                        FROM adset_audiences a
                        JOIN meta_daily_insights m ON CAST(m.entity_id AS VARCHAR) = CAST(a.adset_id AS VARCHAR)
                                                  AND m.level = 'adset'
                        WHERE CAST(m.date AS DATE) <= CAST(? AS DATE)
                          AND COALESCE(m.spend, 0.0) > 0
                        GROUP BY 1, 2, 3, 4
                        HAVING SUM(COALESCE(m.spend, 0.0)) > 0
                        ORDER BY sp DESC
                    """, [cutoff]).fetchall()
                except Exception:
                    aud_rows = []

            if has_mdi:
                try:
                    evn_rows = con.execute("""
                        WITH camp_span AS (
                            SELECT CAST(campaign_id AS VARCHAR) AS cid, MIN(CAST(date AS DATE)) AS camp_start
                            FROM meta_daily_insights
                            WHERE level = 'campaign' AND CAST(date AS DATE) <= CAST(? AS DATE) AND COALESCE(spend, 0) > 0
                            GROUP BY 1
                        ),
                        ad_span AS (
                            SELECT CAST(entity_id AS VARCHAR) AS aid,
                                   CAST(ANY_VALUE(campaign_id) AS VARCHAR) AS cid,
                                   MIN(CAST(date AS DATE)) AS ad_start,
                                   SUM(COALESCE(spend, 0.0)) AS sp,
                                   SUM(COALESCE(purchase_value, 0.0)) AS rv
                            FROM meta_daily_insights
                            WHERE level = 'ad' AND CAST(date AS DATE) <= CAST(? AS DATE) AND COALESCE(spend, 0) > 0
                            GROUP BY 1
                        )
                        SELECT CASE WHEN DATE_DIFF('day', c.camp_start, a.ad_start) > 7 THEN 'existing' ELSE 'new' END AS grp,
                               COUNT(*) AS n_ads,
                               SUM(a.sp) AS sp,
                               SUM(a.rv) AS rv
                        FROM ad_span a
                        JOIN camp_span c ON c.cid = a.cid
                        GROUP BY 1
                    """, [cutoff, cutoff]).fetchall()
                except Exception:
                    evn_rows = []

                try:
                    # Profitable campaign daily spend sweet spot
                    sp_rows = con.execute("""
                        SELECT CAST(entity_id AS VARCHAR) AS cid,
                               SUM(COALESCE(spend, 0.0)) / NULLIF(COUNT(DISTINCT date), 0) AS daily_sp,
                               SUM(COALESCE(purchase_value, 0.0)) / NULLIF(SUM(COALESCE(spend, 0.0)), 0) AS roas
                        FROM meta_daily_insights
                        WHERE level = 'campaign'
                          AND CAST(date AS DATE) <= CAST(? AS DATE)
                          AND COALESCE(spend, 0.0) > 0
                        GROUP BY 1
                        HAVING COUNT(DISTINCT date) >= 5 AND SUM(COALESCE(spend, 0.0)) > 0
                    """, [cutoff]).fetchall()
                    prof_daily = [float(r[1]) for r in sp_rows if r[1] and r[2] and float(r[2]) >= 0.90 * be]
                    all_daily = [float(r[1]) for r in sp_rows if r[1]]
                    if prof_daily:
                        sweet_spot_daily = float(np.median(prof_daily))
                    elif all_daily:
                        sweet_spot_daily = float(np.median(all_daily))
                except Exception:
                    sweet_spot_daily = 0.0

                if _table_exists(con, "meta_creatives", schema="raw"):
                    try:
                        enh_rows = con.execute("""
                            SELECT LOWER(CAST(rc.advantage_plus_creative_on AS VARCHAR)) AS enh_on,
                                   COUNT(DISTINCT rc.ad_id) AS n_ads,
                                   SUM(COALESCE(m.spend, 0.0)) AS sp,
                                   SUM(COALESCE(m.purchase_value, 0.0)) AS rv
                            FROM raw.meta_creatives rc
                            JOIN meta_daily_insights m ON CAST(m.entity_id AS VARCHAR) = CAST(rc.ad_id AS VARCHAR)
                                                      AND m.level = 'ad'
                            WHERE CAST(m.date AS DATE) <= CAST(? AS DATE)
                              AND rc.advantage_plus_creative_on IS NOT NULL
                              AND COALESCE(m.spend, 0.0) > 0
                            GROUP BY 1
                        """, [cutoff]).fetchall()
                    except Exception:
                        enh_rows = []
        finally:
            con.close()

    levers: list[dict[str, Any]] = []

    # ---- Lever 1: Placement & Aspect Routing (+3% to +10%)
    ar_roas_list = [(str(r[0]), int(r[1]), float(r[2]), float(r[3]) / float(r[2])) for r in aspect_rows if float(r[2]) > 0]
    pl_roas_map = {str(r[0]).lower(): (int(r[1]), float(r[2]), float(r[3]) / float(r[2])) for r in placement_rows if float(r[2]) > 0}
    raw_pl_lift = 0.055
    pl_basis = "Empirical placement routing prior"
    if len(ar_roas_list) >= 2:
        tot_sp_ar = sum(x[2] for x in ar_roas_list)
        avg_ar_roas = sum(x[2] * x[3] for x in ar_roas_list) / max(tot_sp_ar, 1.0)
        best_ar = max(ar_roas_list, key=lambda x: x[3])
        worst_ar = min(ar_roas_list, key=lambda x: x[3])
        spread = (best_ar[3] - worst_ar[3]) / max(avg_ar_roas, 0.25)
        raw_pl_lift = 0.03 + 0.07 * max(0.0, spread)
        pl_basis = f"Account aspect variance ({best_ar[0]} {best_ar[3]:.2f}x vs {worst_ar[0]} {worst_ar[3]:.2f}x ROAS)"
    if "manual" in pl_roas_map and any("advantage" in k for k in pl_roas_map):
        m_n, _, m_ro = pl_roas_map["manual"]
        a_key = next(k for k in pl_roas_map if "advantage" in k)
        _, _, a_ro = pl_roas_map[a_key]
        if a_ro > 0 and m_ro > a_ro:
            raw_pl_lift = max(raw_pl_lift, 0.035 + 0.35 * ((m_ro / a_ro) - 1.0))
            pl_basis += f"; manual placements {m_ro:.2f}x vs auto {a_ro:.2f}x ({m_n} ad sets)"

    if paired_aspects:
        pl_lift_pct = round(_clamp(raw_pl_lift * 100.0 + 1.5, 4.5, 9.5), 1)
        pl_detail = (
            f"Uploaded batch includes both 9:16 ({sum(a == '9:16' for a in aspects)}) and "
            f"4:5/1:1 ({sum(a in ('4:5', '1:1') for a in aspects)}) cuts — routing each to its native placement eliminates cropping loss."
        )
        pl_rec = "Split-route 9:16 assets exclusively to Reels & Stories and 4:5/1:1 assets exclusively to Feed & Explore."
        rec_placements = "Aspect-locked: 9:16 -> Reels & Stories; 4:5 & 1:1 -> Feed & Explore"
    elif has_916:
        pl_lift_pct = round(_clamp(raw_pl_lift * 100.0, 3.0, 8.5), 1)
        pl_detail = "Uploaded assets are 9:16 vertical — locking placements to Reels & Stories prevents Feed cropping waste."
        pl_rec = "Lock delivery to Instagram/Facebook Reels & Stories; add 4:5 or 1:1 cuts to unlock Feed inventory."
        rec_placements = "Manual Reels & Stories only (9:16)"
    elif has_feed:
        pl_lift_pct = round(_clamp(raw_pl_lift * 100.0, 3.0, 8.5), 1)
        pl_detail = "Uploaded assets are 4:5 / 1:1 — locking delivery to Feed & Explore prevents letterboxed Stories impressions."
        pl_rec = "Lock delivery to Feed, Explore & Profile Feed; add 9:16 cuts to unlock Reels & Stories."
        rec_placements = "Manual Feed & Explore only (4:5 / 1:1)"
    else:
        pl_lift_pct = round(_clamp(raw_pl_lift * 100.0 * 0.75, 3.0, 6.5), 1)
        pl_detail = "Uploaded assets are 16:9 landscape — restricting to Feed & Video Feeds limits mobile vertical loss."
        pl_rec = "Restrict to Feed & Video Feeds and produce 4:5 + 9:16 mobile-native versions for full scale."
        rec_placements = "Manual Feed & Video Feeds (16:9)"

    levers.append({
        "id": "placement_aspect_routing",
        "label": "Placement & Aspect Routing",
        "roas_lift_pct": pl_lift_pct,
        "basis": pl_basis,
        "detail": pl_detail,
        "recommendation": pl_rec,
    })

    # ---- Lever 2: Winning Audience & Demographics (+4% to +14%)
    # Focus on cold prospecting (TOF / non-retargeting) when present so cold launches are realistic
    prosp_rows = [
        r for r in aud_rows
        if "retarget" not in str(r[1]).lower() and str(r[0]).upper() not in ("BOF", "MOF+BOF")
    ]
    use_aud = prosp_rows if prosp_rows else aud_rows
    win_aud_type = "broad + lookalike"
    win_gender = "all genders"
    win_age = "25-54"
    aud_lift_pct = 6.5
    aud_basis = "Account audience cohort prior"
    aud_detail = "Focuses spend on the account's historically strongest prospecting demographics instead of unfiltered defaults."

    if use_aud:
        tot_aud_sp = sum(float(r[5]) for r in use_aud)
        avg_aud_roas = sum(float(r[6]) for r in use_aud) / max(tot_aud_sp, 1.0)
        # Keep segments with meaningful share of spend (>= 2% of total or >= 5 ad sets)
        min_seg_sp = max(1000.0, tot_aud_sp * 0.02)
        qualified = [r for r in use_aud if float(r[5]) >= min_seg_sp or int(r[4]) >= 5] or use_aud
        ranked = sorted(
            qualified,
            key=lambda r: (
                (float(r[6]) / max(float(r[5]), 1.0)) * (int(r[4]) / (int(r[4]) + 6.0)),
                float(r[5]),
            ),
            reverse=True,
        )
        top = ranked[0]
        top_n = int(top[4])
        top_sp = float(top[5])
        top_roas = float(top[6]) / max(top_sp, 1.0)

        # Combine top 1-2 winning audience types for a practical launch recommendation
        second = next((r for r in ranked[1:] if str(r[1]).lower() != str(top[1]).lower()), None)
        if second and (float(second[6]) / max(float(second[5]), 1.0)) >= 0.92 * avg_aud_roas:
            win_aud_type = f"{top[1]} + {second[1]}"
        else:
            win_aud_type = str(top[1])
        win_gender = str(top[2]) or "all genders"
        win_age = str(top[3]) or "18-65"

        raw_rel = (top_roas / max(avg_aud_roas, 0.25)) - 1.0
        shrink = (top_n / (top_n + 20.0)) * 0.35
        shrunk_pct = (0.04 + max(0.0, raw_rel) * shrink) * 100.0
        aud_lift_pct = round(_clamp(shrunk_pct, 4.0, 14.0), 1)
        aud_basis = (
            f"adset_audiences x meta_daily_insights ({top_n} ad sets, {top_roas:.2f}x vs {avg_aud_roas:.2f}x prospecting avg)"
        )
        aud_detail = (
            f"Winning prospecting segment is {win_aud_type} ({win_gender}, age {win_age}) at {top_roas:.2f}x ROAS "
            f"versus {avg_aud_roas:.2f}x account prospecting average."
        )

    levers.append({
        "id": "audience_demographics",
        "label": "Winning Audience & Demographics",
        "roas_lift_pct": aud_lift_pct,
        "basis": aud_basis,
        "detail": aud_detail,
        "recommendation": f"Target {win_aud_type} ({win_gender}, age {win_age}) with buyer exclusions where appropriate.",
    })

    # ---- Lever 3: Campaign Placement Structure (+2% to +9%)
    evn_map = {str(r[0]): (int(r[1]), float(r[2]), float(r[3]) / max(float(r[2]), 1.0)) for r in evn_rows if float(r[2]) > 0}
    pb_lp_text, pb_lp_rel = _read_playbook_text(root, ("launch_placement", "campaign_structure"))
    struct_lift_pct = 4.5
    struct_basis = "Empirical campaign structure prior"
    struct_rec = "Launch into a proven active scaling campaign (or dedicated structured test ad set) to avoid learning-phase dilution."
    rec_structure = "Existing proven campaign (new ad set)"

    if "existing" in evn_map and "new" in evn_map:
        ex_n, _, ex_roas = evn_map["existing"]
        nw_n, _, nw_roas = evn_map["new"]
        if ex_roas >= nw_roas:
            raw_rel = (ex_roas / max(nw_roas, 0.25)) - 1.0
            shrink = (min(ex_n, nw_n) / (min(ex_n, nw_n) + 35.0)) * 0.11
            struct_lift_pct = round(_clamp((0.025 + raw_rel * shrink) * 100.0, 2.0, 9.0), 1)
            struct_basis = f"Warehouse launch history: Existing campaign ads {ex_roas:.2f}x ({ex_n} ads) vs New campaign {nw_roas:.2f}x ({nw_n} ads)"
            struct_detail = (
                f"In this account, creatives added to proven running campaigns averaged {ex_roas:.2f}x ROAS "
                f"versus {nw_roas:.2f}x in brand-new cold campaigns."
            )
            struct_rec = "Add these creatives as a fresh ad set inside your top proven scaling campaign instead of spinning up a cold campaign."
            rec_structure = "Add to existing proven campaign"
        else:
            raw_rel = (nw_roas / max(ex_roas, 0.25)) - 1.0
            shrink = (min(ex_n, nw_n) / (min(ex_n, nw_n) + 35.0)) * 0.11
            struct_lift_pct = round(_clamp((0.025 + raw_rel * shrink) * 100.0, 2.0, 9.0), 1)
            struct_basis = f"Warehouse launch history: Dedicated new campaign {nw_roas:.2f}x ({nw_n} ads) vs Existing {ex_roas:.2f}x ({ex_n} ads)"
            struct_detail = (
                f"In this account, dedicated new test campaigns outperformed existing-campaign additions "
                f"({nw_roas:.2f}x vs {ex_roas:.2f}x ROAS) by preventing incumbent spend starvation."
            )
            struct_rec = "Launch in a dedicated new ABO/CBO test campaign so incumbents do not starve delivery."
            rec_structure = "Dedicated new test campaign"
    else:
        struct_detail = "Structured campaign placement protects early impressions from incumbent starvation and fragmented learning."

    if pb_lp_rel:
        struct_basis += f" + saved playbook ({pb_lp_rel})"
        if "new campaign" in pb_lp_text.lower() and "starvation" in pb_lp_text.lower() and "existing" not in evn_map:
            rec_structure = "Dedicated test campaign (per playbook)"

    levers.append({
        "id": "campaign_structure",
        "label": "Campaign Placement Structure",
        "roas_lift_pct": struct_lift_pct,
        "basis": struct_basis,
        "detail": struct_detail,
        "recommendation": struct_rec,
    })

    # ---- Lever 4: Advantage+ Creative Enhancements OFF (+3% to +7%)
    enh_map = {str(r[0]).lower(): (int(r[1]), float(r[2]), float(r[3]) / max(float(r[2]), 1.0)) for r in enh_rows if float(r[2]) > 0}
    _, pb_enh_rel = _read_playbook_text(root, ("enhancements",))
    if "false" in enh_map and "true" in enh_map:
        off_n, _, off_roas = enh_map["false"]
        on_n, _, on_roas = enh_map["true"]
        raw_rel = max(0.0, (off_roas / max(on_roas, 0.25)) - 1.0)
        shrink = (min(off_n, on_n) / (min(off_n, on_n) + 40.0)) * 0.13
        enh_lift_pct = round(_clamp((0.03 + raw_rel * shrink) * 100.0, 3.0, 7.0), 1)
        enh_basis = f"Account Enhancements audit: OFF {off_roas:.2f}x ({off_n} ads) vs ON {on_roas:.2f}x ({on_n} ads)"
        enh_detail = (
            f"Locking all 22 Advantage+ Creative Enhancements OFF preserves creative fidelity "
            f"(account empirical ROAS: {off_roas:.2f}x OFF vs {on_roas:.2f}x ON)."
        )
    else:
        enh_lift_pct = 4.5
        enh_basis = "Conservative empirical prior (22 Advantage+ enhancements locked OFF)"
        enh_detail = (
            "Locking all 22 Meta Advantage+ Creative Enhancements OFF prevents auto-cropping, "
            "unwanted music/filters, and AI text mutations that dilute brand conversion rates."
        )
    if pb_enh_rel:
        enh_basis += f" + saved playbook ({pb_enh_rel})"

    levers.append({
        "id": "enhancements_off",
        "label": "Advantage+ Creative Enhancements OFF",
        "roas_lift_pct": enh_lift_pct,
        "basis": enh_basis,
        "detail": enh_detail,
        "recommendation": "Explicitly opt out of all 22 Meta Advantage+ Creative Enhancements at ad creation.",
    })

    # ---- Lever 5: Optimal Starting Budget Pacing (+0% to +6%)
    if sweet_spot_daily <= 0:
        ad_spends = [
            e["recent_daily_spend"]
            for e in store.get("entities") or []
            if e.get("level") == "campaign" and e.get("recent_daily_spend", 0) > 0
        ]
        sweet_spot_daily = float(np.median(ad_spends)) if ad_spends else max(2000.0, float(daily_budget))

    # Scale sweet spot modestly with batch size so 1-ad vs 10-ad campaigns are judged realistically
    batch_sweet_spot = sweet_spot_daily * (0.65 + 0.12 * min(n_files, 10))
    ratio = float(daily_budget) / max(batch_sweet_spot, 100.0)

    if 0.55 <= ratio <= 1.45:
        closeness = 1.0 - min(1.0, abs(ratio - 1.0) / 0.55)
        pace_lift_pct = round(_clamp(3.0 + 3.0 * closeness, 3.0, 6.0), 1)
        pace_detail = (
            f"Starting budget ({daily_budget:,.0f}/day) sits inside the account's proven efficiency band "
            f"(~{batch_sweet_spot:,.0f}/day for {n_files} creative{'s' if n_files != 1 else ''})."
        )
        pace_rec = "Hold starting daily budget steady for 3–4 days to exit learning cleanly, then scale winners +20% every 3 days."
    elif ratio < 0.55:
        pace_lift_pct = 2.0
        pace_detail = (
            f"Starting budget ({daily_budget:,.0f}/day) is below the account's sweet spot (~{batch_sweet_spot:,.0f}/day), "
            "which can slow learning exit across too many ads."
        )
        pace_rec = f"Consolidate into fewer ad sets (or lift budget toward {batch_sweet_spot * 0.75:,.0f}/day) to clear learning faster."
    else:
        overshoot = ratio - 1.45
        pace_lift_pct = round(_clamp(2.5 - 2.0 * overshoot, 0.0, 2.5), 1)
        pace_detail = (
            f"Warning: starting at {daily_budget:,.0f}/day is {ratio:.1f}x above the account's proven day-1 sweet spot "
            f"(~{batch_sweet_spot:,.0f}/day), risking day-1 auction CPM inflation."
        )
        pace_rec = f"Start closer to {batch_sweet_spot:,.0f}/day and ramp +20% every 72h once ROAS clears {be:.2f}x."

    levers.append({
        "id": "budget_pacing",
        "label": "Optimal Starting Budget Pacing",
        "roas_lift_pct": pace_lift_pct,
        "basis": f"Account profitable campaign daily spend sweet spot (~{batch_sweet_spot:,.0f}/day)",
        "detail": pace_detail,
        "recommendation": pace_rec,
    })

    # Compound conservatively with interaction damping so total lift stays strictly in [+8%, +45%]
    raw_mult = 1.0
    for lv in levers:
        raw_mult *= (1.0 + lv["roas_lift_pct"] / 100.0)
    # Apply gentle interaction damping (overlap between levers in live auctions)
    damped_lift = (raw_mult - 1.0) * 0.82
    total_roas_mult = _clamp(1.0 + damped_lift, 1.08, 1.45)

    # Optimizations also reduce creative fatigue slope by ~12% to 20%
    decay_reduction_mult = _clamp(1.0 - (0.12 + 0.22 * (total_roas_mult - 1.08)), 0.80, 0.88)

    return {
        "total_roas_mult": round(total_roas_mult, 4),
        "total_roas_lift_pct": round((total_roas_mult - 1.0) * 100.0, 2),
        "decay_reduction_mult": round(decay_reduction_mult, 4),
        "decay_reduction_pct": round((1.0 - decay_reduction_mult) * 100.0, 1),
        "sweet_spot_daily_budget": round(batch_sweet_spot, 2),
        "levers": levers,
        "recommended_setup": {
            "audience": win_aud_type,
            "age_range": win_age,
            "gender": win_gender,
            "placements": rec_placements,
            "structure": rec_structure,
            "enhancements_off": True,
            "enhancements_locked_count": 22,
            "starting_daily_budget": round(batch_sweet_spot, 2),
        },
    }


# ------------------------------------------------------------------ 3. Trajectory & Campaign Simulator

def _build_query_sem_text(scan: dict[str, Any], attrs: dict[str, Any]) -> str:
    parts = []
    for k, label in (
        ("format", "format"),
        ("funnel_stage", "funnel"),
        ("audience_type", "audience"),
        ("gender_target", "gender"),
        ("age_range", "age"),
        ("placements", "placements"),
        ("el_angle", "angle"),
        ("el_aspect_ratio", "aspect"),
        ("el_v2_shoot_style", "shoot_style"),
        ("el_v2_shot_type", "shot_type"),
        ("el_v2_setting", "setting"),
        ("el_v2_talent_gender", "talent"),
        ("el_v2_text_overlay_type", "text_overlay"),
        ("el_hook_type", "hook_type"),
        ("el_offer_type", "offer"),
        ("el_summary", "summary"),
        ("el_hook_note", "hook"),
        ("headline", "headline"),
        ("primary_text", "copy"),
    ):
        v = _clean_str(attrs.get(k))
        if v:
            parts.append(f"{label}: {v[:360]}")
    cat = _clean_str(scan.get("product_category"))
    if cat and cat != "general_product":
        parts.append(f"category: {cat}")
    parts.append(f"ad: {Path(_clean_str(scan.get('name')) or 'creative').stem}")
    return " | ".join(parts)


def _lexical_attr_neighbors(
    store: dict[str, Any],
    scan: dict[str, Any],
    attrs: dict[str, Any],
    *,
    limit: int = 10,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Deterministic attribute + token lookalike matcher used when offline hash query meets a Gemini-embedded store."""
    entities = [e for e in (store.get("entities") or []) if e.get("level") == "ad" and _safe_float(e.get("spend")) > 0]
    if not entities:
        return [], {}

    spends = np.array([_safe_float(e.get("spend")) for e in entities], dtype=np.float64)
    min_sp = max(500.0, float(np.percentile(spends, 35))) if len(spends) > 8 else 100.0
    pool = [e for e in entities if _safe_float(e.get("spend")) >= min_sp and int(e.get("active_days") or 0) >= 5]
    if len(pool) < limit:
        pool = [e for e in entities if int(e.get("active_days") or 0) >= 3] or entities

    q_fmt = _clean_str(attrs.get("format")).lower()
    q_ar = _clean_str(attrs.get("el_aspect_ratio")).lower()
    q_angle = _clean_str(attrs.get("el_angle")).lower()
    q_style = _clean_str(attrs.get("el_v2_shoot_style")).lower()
    q_cat = _clean_str(scan.get("product_category")).lower()
    q_toks = set(_stem_tokens(f"{scan.get('name', '')} {q_cat} {q_angle} {scan.get('headline', '')} {scan.get('primary_text', '')}"))
    q_toks -= _FILENAME_STOPWORDS
    if q_cat and q_cat != "general_product":
        q_toks.add(q_cat)
        if q_cat.endswith("s") and len(q_cat) > 4:
            q_toks.add(q_cat[:-1])

    scored: list[tuple[float, dict[str, Any]]] = []
    for e in pool:
        ea = e.get("attrs") or {}
        score = 0.22  # base prior for same account
        if q_fmt and _clean_str(e.get("format")).lower() == q_fmt:
            score += 0.16
        e_ar = _clean_str(ea.get("el_aspect_ratio")).lower()
        if q_ar and e_ar:
            if e_ar == q_ar:
                score += 0.20
            elif (q_ar in ("4:5", "1:1") and e_ar in ("4:5", "1:1")):
                score += 0.10
        e_angle = _clean_str(ea.get("el_angle")).lower()
        if q_angle and e_angle and (q_angle in e_angle or e_angle in q_angle or any(w in e_angle for w in q_angle.split("_") if len(w) > 3)):
            score += 0.14
        e_style = _clean_str(ea.get("el_v2_shoot_style")).lower()
        if q_style and e_style and any(w in e_style for w in q_style.split("_") if len(w) > 3):
            score += 0.08

        e_text = " ".join([
            _clean_str(e.get("entity_name")),
            _clean_str(e.get("campaign_name")),
            _clean_str(ea.get("headline")),
            _clean_str(ea.get("primary_text")),
            _clean_str(ea.get("el_summary")),
        ]).lower()
        if q_toks:
            hits = sum(1 for t in q_toks if len(t) >= 3 and t in e_text)
            if hits > 0:
                score += min(0.28, 0.16 * hits)

        # Mild tie-break toward higher-confidence spend history
        sp_bonus = min(0.06, 0.01 * math.log1p(_safe_float(e.get("spend")) / 1000.0))
        scored.append((min(0.95, score + sp_bonus), e))

    scored.sort(key=lambda x: (-x[0], -_safe_float(x[1].get("spend"))))
    top = scored[:max(1, min(limit, len(scored)))]

    neighbors = []
    for sim, e in top:
        ea = e.get("attrs") or {}
        neighbors.append({
            "entity_id": e["entity_id"],
            "entity_name": e["entity_name"],
            "level": e["level"],
            "campaign_name": e["campaign_name"],
            "adset_name": e["adset_name"],
            "format": e["format"],
            "funnel_stage": e["funnel_stage"],
            "audience_type": e["audience_type"],
            "bucket": e["bucket"],
            "is_live": e["is_live"],
            "active_days": e["active_days"],
            "spend": e["spend"],
            "revenue": e["revenue"],
            "roas": e["roas"],
            "gp": e["gp"],
            "decay_lambda": e["decay_lambda"],
            "elasticity_b": e["elasticity_b"],
            "age_buckets": e.get("age_buckets") or {},
            "similarity": round(float(sim), 4),
            "sem_similarity": round(float(sim), 4),
            "perf_similarity": None,
            "coords": e["coords"],
            "attrs": {
                k: ea.get(k)
                for k in ("el_angle", "el_aspect_ratio", "el_v2_shoot_style", "el_hook_type", "age_range", "gender_target", "thumbnail_url")
            },
        })

    be = _safe_float((store.get("meta") or {}).get("breakeven_roas"), 2.5)
    w_raw = np.array(
        [max(0.05, n["similarity"] + 0.15) * math.log1p(max(n["spend"], 10.0)) for n in neighbors],
        dtype=np.float64,
    )
    w_norm = w_raw / float(w_raw.sum())
    roas_vals = np.array([n["roas"] for n in neighbors], dtype=np.float64)
    lam_vals = np.array([n["decay_lambda"] for n in neighbors], dtype=np.float64)
    b_vals = np.array([n["elasticity_b"] for n in neighbors], dtype=np.float64)
    cohort = {
        "count": len(neighbors),
        "weighted_roas": round(float(np.sum(w_norm * roas_vals)), 3),
        "p20_roas": round(float(np.percentile(roas_vals, 20)), 3),
        "p50_roas": round(float(np.percentile(roas_vals, 50)), 3),
        "p80_roas": round(float(np.percentile(roas_vals, 80)), 3),
        "weighted_decay_lambda": round(float(np.sum(w_norm * lam_vals)), 5),
        "weighted_elasticity_b": round(float(np.sum(w_norm * b_vals)), 3),
        "total_spend": round(float(sum(n["spend"] for n in neighbors)), 2),
        "profitable_share": round(sum(1 for n in neighbors if n["roas"] >= be) / len(neighbors), 3),
    }
    return neighbors, cohort


def _estimate_neighbor_coords(neighbors: list[dict[str, Any]], key: str) -> list[float]:
    if not neighbors:
        return [0.0, 0.0, 0.0]
    w_raw = np.array(
        [max(0.05, _safe_float(n.get("similarity"), 0.0) + 0.15) * math.log1p(max(_safe_float(n.get("spend"), 10.0), 10.0))
         for n in neighbors],
        dtype=np.float64,
    )
    w_sum = float(w_raw.sum())
    w = w_raw / w_sum if w_sum > 1e-12 else np.full(len(neighbors), 1.0 / len(neighbors))
    mat = np.array([((n.get("coords") or {}).get(key) or [0.0, 0.0, 0.0]) for n in neighbors], dtype=np.float64)
    coord = np.sum(mat * w[:, None], axis=0)
    return [round(float(_clamp(x, -1.25, 1.25)), 4) for x in coord]


def _predict_bucket(roas_h: float, w1_roas: float, end_roas: float, be: float, decay_lambda: float) -> str:
    if roas_h >= be and decay_lambda <= 0.014:
        return "evergreen_scaler"
    if (w1_roas >= be) and (decay_lambda > 0.014 or (w1_roas > 0 and end_roas < 0.72 * w1_roas)):
        return "fast_burner"
    if roas_h >= 0.85 * be:
        return "steady_core"
    return "sub_breakeven"


def _simulate_trajectory(
    *,
    base_roas: float,
    daily_budget: float,
    ref_daily_spend: float,
    horizon_days: int,
    decay_lambda: float,
    elasticity_b: float,
    be: float,
    lo_ratio: float,
    hi_ratio: float,
    is_optimized: bool = False,
) -> dict[str, Any]:
    sp_ratio = _clamp(daily_budget / max(ref_daily_spend, 100.0), 0.25, 4.5)
    scale_mult = sp_ratio ** (elasticity_b - 1.0)

    daily_rows: list[dict[str, Any]] = []
    cum_spend = 0.0
    cum_rev = 0.0
    cum_gp = 0.0
    prof_days = 0

    for d in range(1, horizon_days + 1):
        if d <= 3:
            ramp = (0.94 + 0.02 * d) if is_optimized else (0.86 + 0.045 * d)
        else:
            ramp = 1.0
        decay_mult = math.exp(-decay_lambda * (d - 1))
        roas_d = max(0.10, base_roas * scale_mult * ramp * decay_mult)
        rev_d = daily_budget * roas_d
        gp_d = (rev_d / be) - daily_budget if be > 0 else 0.0

        cum_spend += daily_budget
        cum_rev += rev_d
        cum_gp += gp_d
        if roas_d >= be:
            prof_days += 1

        daily_rows.append({
            "day": d,
            "spend": round(daily_budget, 2),
            "revenue": round(rev_d, 2),
            "gp": round(gp_d, 2),
            "roas": round(roas_d, 3),
            "p20_roas": round(max(0.05, roas_d * lo_ratio), 3),
            "p80_roas": round(roas_d * hi_ratio, 3),
            "cum_spend": round(cum_spend, 2),
            "cum_revenue": round(cum_rev, 2),
            "cum_gp": round(cum_gp, 2),
            "cum_roas": round(cum_rev / max(cum_spend, 1e-6), 3),
        })

    tot_roas = cum_rev / max(cum_spend, 1e-6)
    w1_slice = daily_rows[: min(7, len(daily_rows))]
    w1_roas = sum(r["revenue"] for r in w1_slice) / max(sum(r["spend"] for r in w1_slice), 1e-6)
    return {
        "daily_budget": round(daily_budget, 2),
        "total_spend": round(cum_spend, 2),
        "total_revenue": round(cum_rev, 2),
        "total_gp": round(cum_gp, 2),
        "roas": round(tot_roas, 3),
        "w1_roas": round(w1_roas, 3),
        "day1_roas": daily_rows[0]["roas"] if daily_rows else 0.0,
        "day_end_roas": daily_rows[-1]["roas"] if daily_rows else 0.0,
        "p20_roas": round(max(0.05, tot_roas * lo_ratio), 3),
        "p80_roas": round(tot_roas * hi_ratio, 3),
        "profitable_days": prof_days,
        "daily": daily_rows,
    }


def _trajectory_delta(without_opt: dict[str, Any], with_opt: dict[str, Any]) -> dict[str, Any]:
    wo_roas = _safe_float(without_opt.get("roas"), 0.0)
    wi_roas = _safe_float(with_opt.get("roas"), 0.0)
    extra_roas = wi_roas - wo_roas
    extra_roas_pct = ((wi_roas / wo_roas) - 1.0) * 100.0 if wo_roas > 1e-6 else 0.0
    return {
        "extra_roas": round(extra_roas, 3),
        "extra_roas_pct": round(extra_roas_pct, 2),
        "extra_revenue": round(_safe_float(with_opt.get("total_revenue")) - _safe_float(without_opt.get("total_revenue")), 2),
        "extra_gp": round(_safe_float(with_opt.get("total_gp")) - _safe_float(without_opt.get("total_gp")), 2),
    }


def _default_daily_budget(store: dict[str, Any], n_files: int) -> float:
    entities = store.get("entities") or []
    live_camps = [
        e["recent_daily_spend"]
        for e in entities
        if e.get("level") == "campaign" and e.get("is_live") and e.get("recent_daily_spend", 0) > 0
    ]
    if live_camps:
        base = float(np.median(live_camps))
    else:
        all_camps = [
            e["recent_daily_spend"]
            for e in entities
            if e.get("level") == "campaign" and e.get("recent_daily_spend", 0) > 0
        ]
        if all_camps:
            base = float(np.median(all_camps))
        else:
            ad_sp = [e["recent_daily_spend"] for e in entities if e.get("level") == "ad" and e.get("recent_daily_spend", 0) > 0]
            base = (float(np.median(ad_sp)) * min(max(n_files, 1), 5)) if ad_sp else 5000.0
    return round(max(1000.0, base), -2)


def _compute_spend_weights(creative_models: list[dict[str, Any]]) -> list[float]:
    """Meta auction winner-take-most spend weights with slight placement-pocket diversity regularization."""
    n = len(creative_models)
    if n <= 1:
        return [1.0] * n

    scores = np.array(
        [m["early_roas_score"] * m["quality_modifier"] for m in creative_models],
        dtype=np.float64,
    )
    temp = max(0.35, 0.25 * max(float(np.mean(scores)), 1.0))
    shifted = (scores - float(np.max(scores))) / temp
    w = np.exp(shifted)
    w = w / float(np.sum(w))

    # Modest placement-pocket diversity bonus if both Reels/Stories and Feed are represented
    fams = [m["placement_family"] for m in creative_models]
    if len(set(fams)) >= 2:
        fam_counts: dict[str, int] = {}
        for f in fams:
            fam_counts[f] = fam_counts.get(f, 0) + 1
        for i, f in enumerate(fams):
            if fam_counts[f] < n / 2.0:
                w[i] *= 1.08
        w = w / float(np.sum(w))

    # Ensure no creative gets literally 0% in pre-launch testing (minimum exploration floor)
    floor = min(0.03, 0.30 / n)
    w = np.maximum(w, floor)
    w = w / float(np.sum(w))
    return [float(x) for x in w]


def _aggregate_consolidated(
    *,
    creative_models: list[dict[str, Any]],
    weights: list[float],
    daily_budget: float,
    horizon_days: int,
    diversity_cushion: float,
    opt_mult: float,
    opt_decay_mult: float,
    be: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Aggregate day-by-day trajectories across N creatives under winner-take-most spend allocation."""
    def _run(optimized: bool) -> dict[str, Any]:
        per_asset = []
        for m, wt in zip(creative_models, weights):
            alloc_daily = max(50.0, daily_budget * wt)
            base_r = m["base_roas_without"] * (opt_mult if optimized else 1.0)
            lam = m["decay_lambda"] * diversity_cushion * (opt_decay_mult if optimized else 1.0)
            tr = _simulate_trajectory(
                base_roas=base_r,
                daily_budget=alloc_daily,
                ref_daily_spend=m["ref_daily_spend"],
                horizon_days=horizon_days,
                decay_lambda=lam,
                elasticity_b=m["elasticity_b"],
                be=be,
                lo_ratio=m["lo_ratio"],
                hi_ratio=m["hi_ratio"],
                is_optimized=optimized,
            )
            per_asset.append((tr, m))

        daily_agg: list[dict[str, Any]] = []
        cum_sp = 0.0
        cum_rv = 0.0
        cum_gp = 0.0
        prof_days = 0

        for idx in range(horizon_days):
            sp_d = sum(tr["daily"][idx]["spend"] for tr, _ in per_asset)
            rv_d = sum(tr["daily"][idx]["revenue"] for tr, _ in per_asset)
            rv_p20 = sum(tr["daily"][idx]["spend"] * tr["daily"][idx]["p20_roas"] for tr, _ in per_asset)
            rv_p80 = sum(tr["daily"][idx]["spend"] * tr["daily"][idx]["p80_roas"] for tr, _ in per_asset)
            ro_d = rv_d / max(sp_d, 1e-6)
            gp_d = (rv_d / be) - sp_d if be > 0 else 0.0

            cum_sp += sp_d
            cum_rv += rv_d
            cum_gp += gp_d
            if ro_d >= be:
                prof_days += 1

            daily_agg.append({
                "day": idx + 1,
                "spend": round(sp_d, 2),
                "revenue": round(rv_d, 2),
                "gp": round(gp_d, 2),
                "roas": round(ro_d, 3),
                "p20_roas": round(rv_p20 / max(sp_d, 1e-6), 3),
                "p80_roas": round(rv_p80 / max(sp_d, 1e-6), 3),
                "cum_spend": round(cum_sp, 2),
                "cum_revenue": round(cum_rv, 2),
                "cum_gp": round(cum_gp, 2),
                "cum_roas": round(cum_rv / max(cum_sp, 1e-6), 3),
            })

        tot_roas = cum_rv / max(cum_sp, 1e-6)
        w1_slice = daily_agg[: min(7, len(daily_agg))]
        w1_roas = sum(r["revenue"] for r in w1_slice) / max(sum(r["spend"] for r in w1_slice), 1e-6)
        tot_p20 = sum(r["spend"] * r["p20_roas"] for r in daily_agg) / max(cum_sp, 1e-6)
        tot_p80 = sum(r["spend"] * r["p80_roas"] for r in daily_agg) / max(cum_sp, 1e-6)
        return {
            "daily_budget": round(daily_budget, 2),
            "total_spend": round(cum_sp, 2),
            "total_revenue": round(cum_rv, 2),
            "total_gp": round(cum_gp, 2),
            "roas": round(tot_roas, 3),
            "w1_roas": round(w1_roas, 3),
            "day1_roas": daily_agg[0]["roas"] if daily_agg else 0.0,
            "day_end_roas": daily_agg[-1]["roas"] if daily_agg else 0.0,
            "p20_roas": round(tot_p20, 3),
            "p80_roas": round(tot_p80, 3),
            "profitable_days": prof_days,
            "daily": daily_agg,
            "_per_asset_roas": [tr["roas"] for tr, _ in per_asset],
        }

    return _run(False), _run(True)


def simulate_upload(
    root: str | Path,
    *,
    files: list[dict[str, Any] | str | Path],
    daily_budget: float | None = None,
    horizon_days: int = 30,
    campaign_name: str | None = None,
    objective: str = "roas",
    cutoff_date: str | None = None,
    allow_api: bool = True,
) -> dict[str, Any]:
    """Run full pre-launch simulation for 1..20 uploaded creatives with & without account optimizations."""
    root = Path(root)
    if not files:
        raise ValueError("Provide at least one creative file to simulate.")
    if len(files) > MAX_UPLOAD_FILES:
        files = list(files[:MAX_UPLOAD_FILES])

    horizon_days = int(_clamp(_safe_float(horizon_days, 30), 3, 365))
    objective = _clean_str(objective).lower() or "roas"

    store = build_vector_store(root, cutoff_date=cutoff_date, allow_api=allow_api)
    meta = store["meta"]
    be = max(_safe_float(meta.get("breakeven_roas"), 2.5), 0.25)
    baseline_roas = max(_safe_float(meta.get("baseline_roas"), be), 0.25)
    pooled_b = _clamp(_safe_float(meta.get("pooled_b"), 0.78), 0.45, 0.98)

    if daily_budget is None or _safe_float(daily_budget, 0.0) <= 0:
        eff_daily_budget = _default_daily_budget(store, len(files))
    else:
        eff_daily_budget = float(daily_budget)

    # 1) Vision / heuristic scan per creative
    scans = [scan_uploaded_creative(root, f, allow_api=allow_api) for f in files]

    # 2) Account-learned empirical optimization lifts
    opt_plan = compute_account_optimization_lifts(root, store, scans, eff_daily_budget)
    opt_mult = float(opt_plan["total_roas_mult"])
    opt_decay_mult = float(opt_plan["decay_reduction_mult"])
    rec_setup = opt_plan["recommended_setup"]

    # 3) Per-creative vector encoding, 3D projection, lookalikes, and individual simulation
    creatives_out: list[dict[str, Any]] = []
    creative_models: list[dict[str, Any]] = []

    for idx, sc in enumerate(scans):
        attrs = {
            "format": sc["format"],
            "video_band": "10_18s" if sc["format"] == "video" else "static",
            "funnel_stage": "TOF",
            "audience_type": rec_setup.get("audience") or "broad",
            "gender_target": rec_setup.get("gender") or "all",
            "age_range": rec_setup.get("age_range") or "18-65",
            "placements": "manual",
            "el_angle": sc["angle"],
            "el_aspect_ratio": sc["aspect_ratio"],
            "el_v2_shoot_style": sc["shoot_style"],
            "el_v2_shot_type": sc["shot_type"],
            "el_v2_setting": sc["setting"],
            "el_v2_talent_gender": sc["talent"],
            "el_v2_text_overlay_type": sc["text_overlay"],
            "el_hook_type": sc["hook_type"],
            "el_offer_type": "promo_offer" if sc["offer_present"] else "none",
            "el_summary": sc["visual_summary"],
            "el_hook_note": sc["suggested_hook"],
            "headline": sc["headline"] or sc["suggested_headline"],
            "primary_text": sc["primary_text"],
            "thumb_stop_score": sc["thumb_stop_score"],
            "product_clarity_score": sc["product_clarity_score"],
            "brand_fit_score": sc["brand_fit_score"],
        }
        sem_text = _build_query_sem_text(sc, attrs)
        v_sem = encode_semantic_query(root, sem_text, attrs, store["basis"], allow_api=allow_api)
        sem_xyz = project_with_basis(v_sem, store["basis"]["sem"])

        nbr_res = query_neighbors(store, query_v_sem=v_sem, space="sem", limit=10, min_active_days=7, exclude_early=True)
        neighbors = nbr_res.get("neighbors") or []
        cohort = nbr_res.get("cohort") or {}

        # If offline hash query ran against a Gemini-embedded store (cross-encoder mismatch -> very low similarity),
        # fall back cleanly to deterministic attribute + lexical lookalikes over meaningful-spend historical ads.
        raw_top_sims = [_safe_float(n.get("similarity"), 0.0) for n in neighbors[:5]]
        raw_avg_sim = float(np.mean(raw_top_sims)) if raw_top_sims else 0.0
        cross_space_offline = (
            meta.get("embedding_mode") == "gemini"
            and (not allow_api or os.environ.get("ECOMOS_AI_OFF") == "1")
            and raw_avg_sim < 0.25
        )
        if cross_space_offline or (not neighbors):
            lex_nbrs, lex_coh = _lexical_attr_neighbors(store, sc, attrs, limit=10)
            if lex_nbrs:
                neighbors = lex_nbrs
                cohort = lex_coh
                # Blend semantic coordinates smoothly toward matched lookalikes in the frozen Gemini SVD space
                sem_xyz = _estimate_neighbor_coords(neighbors, "sem")

        perf_xyz = _estimate_neighbor_coords(neighbors, "perf")
        joint_xyz = _estimate_neighbor_coords(neighbors, "joint")
        coords = {"sem": sem_xyz, "perf": perf_xyz, "joint": joint_xyz}

        # Quality modifier gently centered around 1.0, clamped [0.88, 1.14]
        score_ratio = (
            _safe_float(sc["thumb_stop_score"], 7.0)
            + _safe_float(sc["product_clarity_score"], 7.0)
            + _safe_float(sc["brand_fit_score"], 7.0)
        ) / 30.0
        quality_mod = _clamp(1.0 + 0.45 * (score_ratio - 0.70), 0.88, 1.14)

        top_sims = [_safe_float(n.get("similarity"), 0.0) for n in neighbors[:5]]
        avg_sim = float(np.mean(top_sims)) if top_sims else 0.0
        coh_trust = _clamp(0.25 + 0.65 * max(0.0, avg_sim), 0.25, 0.85)
        coh_roas = max(0.0, _safe_float(cohort.get("weighted_roas"), baseline_roas))
        if _safe_float(cohort.get("total_spend"), 0.0) < 500.0:
            coh_trust = min(coh_trust, 0.20)

        # Unoptimized baseline anchored conservatively slightly below blended historical avg
        blended_roas = coh_trust * coh_roas + (1.0 - coh_trust) * baseline_roas
        base_roas_without = max(0.25, blended_roas * quality_mod * 0.94)
        base_roas_with = base_roas_without * opt_mult

        decay_lambda = _clamp(_safe_float(cohort.get("weighted_decay_lambda"), 0.008), 0.001, 0.055)
        raw_b = _clamp(_safe_float(cohort.get("weighted_elasticity_b"), pooled_b), 0.45, 0.96)
        # Regularize daily ad-level elasticity toward realistic campaign-level diminishing returns [0.72, 0.94]
        elasticity_b = _clamp(0.55 * raw_b + 0.45 * 0.85, 0.72, 0.94)

        nbr_daily_spends = [
            _safe_float(n.get("spend"), 0.0) / max(_safe_float(n.get("active_days"), 1.0), 1.0)
            for n in neighbors
            if _safe_float(n.get("spend"), 0.0) > 0
        ]
        p75_nbr = float(np.percentile(nbr_daily_spends, 75)) if nbr_daily_spends else 0.0
        ref_daily_spend = max(500.0, p75_nbr, eff_daily_budget / max(len(scans) * 1.5, 1.5))

        p50 = max(_safe_float(cohort.get("p50_roas"), blended_roas), 0.25)
        p20 = _safe_float(cohort.get("p20_roas"), p50 * 0.75)
        p80 = _safe_float(cohort.get("p80_roas"), p50 * 1.25)
        lo_ratio = _clamp(p20 / p50, 0.62, 0.92)
        hi_ratio = _clamp(p80 / p50, 1.08, 1.48)

        # Fair per-creative starting score (evaluated at equal-split campaign budget) for winner-take-most weighting
        fair_daily = max(250.0, eff_daily_budget / max(len(scans), 1))
        fair_with = _simulate_trajectory(
            base_roas=base_roas_with,
            daily_budget=fair_daily,
            ref_daily_spend=ref_daily_spend,
            horizon_days=min(horizon_days, 14),
            decay_lambda=decay_lambda * opt_decay_mult,
            elasticity_b=elasticity_b,
            be=be,
            lo_ratio=lo_ratio,
            hi_ratio=hi_ratio,
            is_optimized=True,
        )

        # Individual creative trajectories at eff_daily_budget (if run solo)
        solo_without = _simulate_trajectory(
            base_roas=base_roas_without,
            daily_budget=eff_daily_budget,
            ref_daily_spend=ref_daily_spend,
            horizon_days=horizon_days,
            decay_lambda=decay_lambda,
            elasticity_b=elasticity_b,
            be=be,
            lo_ratio=lo_ratio,
            hi_ratio=hi_ratio,
            is_optimized=False,
        )
        solo_with = _simulate_trajectory(
            base_roas=base_roas_with,
            daily_budget=eff_daily_budget,
            ref_daily_spend=ref_daily_spend,
            horizon_days=horizon_days,
            decay_lambda=decay_lambda * opt_decay_mult,
            elasticity_b=elasticity_b,
            be=be,
            lo_ratio=lo_ratio,
            hi_ratio=hi_ratio,
            is_optimized=True,
        )

        # Budget sensitivity tiers for this creative
        tiers = []
        for mult in BUDGET_TIER_MULTS:
            tb = round(eff_daily_budget * mult, 2)
            t_wo = _simulate_trajectory(
                base_roas=base_roas_without,
                daily_budget=tb,
                ref_daily_spend=ref_daily_spend,
                horizon_days=horizon_days,
                decay_lambda=decay_lambda,
                elasticity_b=elasticity_b,
                be=be,
                lo_ratio=lo_ratio,
                hi_ratio=hi_ratio,
                is_optimized=False,
            )
            t_wi = _simulate_trajectory(
                base_roas=base_roas_with,
                daily_budget=tb,
                ref_daily_spend=ref_daily_spend,
                horizon_days=horizon_days,
                decay_lambda=decay_lambda * opt_decay_mult,
                elasticity_b=elasticity_b,
                be=be,
                lo_ratio=lo_ratio,
                hi_ratio=hi_ratio,
                is_optimized=True,
            )
            tiers.append({
                "mult": mult,
                "label": f"{mult:g}x",
                "daily_budget": tb,
                "total_spend": t_wi["total_spend"],
                "without_opt": {"roas": t_wo["roas"], "revenue": t_wo["total_revenue"], "gp": t_wo["total_gp"]},
                "with_opt": {"roas": t_wi["roas"], "revenue": t_wi["total_revenue"], "gp": t_wi["total_gp"]},
                "delta": _trajectory_delta(t_wo, t_wi),
            })

        bucket = _predict_bucket(
            solo_with["roas"],
            solo_with["w1_roas"],
            solo_with["day_end_roas"],
            be,
            decay_lambda * opt_decay_mult,
        )
        bucket_wo = _predict_bucket(
            solo_without["roas"],
            solo_without["w1_roas"],
            solo_without["day_end_roas"],
            be,
            decay_lambda,
        )

        creative_models.append({
            "index": idx,
            "name": sc["name"],
            "aspect_ratio": sc["aspect_ratio"],
            "placement_family": sc["placement_family"],
            "angle": sc["angle"],
            "bucket": bucket,
            "coords": coords,
            "base_roas_without": base_roas_without,
            "early_roas_score": fair_with["roas"],
            "quality_modifier": quality_mod,
            "decay_lambda": decay_lambda,
            "elasticity_b": elasticity_b,
            "ref_daily_spend": ref_daily_spend,
            "lo_ratio": lo_ratio,
            "hi_ratio": hi_ratio,
        })

        creatives_out.append({
            "index": idx,
            "id": f"upload_{idx + 1}_{sc['file_hash'][:8]}",
            "name": sc["name"],
            "file_hash": sc["file_hash"],
            "format": sc["format"],
            "aspect_ratio": sc["aspect_ratio"],
            "width": sc["width"],
            "height": sc["height"],
            "recommended_placement": sc["recommended_placement"],
            "placement_family": sc["placement_family"],
            "scan_source": sc["scan_source"],
            "scan": sc["scan"],
            "coords": coords,
            "bucket": bucket,
            "bucket_label": BUCKETS[bucket]["label"],
            "bucket_without_opt": bucket_wo,
            "quality_modifier": round(quality_mod, 4),
            "decay_lambda": round(decay_lambda, 5),
            "elasticity_b": round(elasticity_b, 3),
            "cohort": cohort,
            "lookalikes": neighbors,
            "without_opt": solo_without,
            "with_opt": solo_with,
            "delta": _trajectory_delta(solo_without, solo_with),
            "budget_tiers": tiers,
        })

    # 4) Consolidated Multi-Creative Campaign Aggregation
    weights = _compute_spend_weights(creative_models)
    n_distinct_angles = len({m["angle"] for m in creative_models})
    n_distinct_aspects = len({m["aspect_ratio"] for m in creative_models})
    diversity_cushion = 1.0 - min(0.28, 0.05 * max(0, n_distinct_angles - 1))

    cons_wo, cons_wi = _aggregate_consolidated(
        creative_models=creative_models,
        weights=weights,
        daily_budget=eff_daily_budget,
        horizon_days=horizon_days,
        diversity_cushion=diversity_cushion,
        opt_mult=opt_mult,
        opt_decay_mult=opt_decay_mult,
        be=be,
    )
    per_asset_wo = cons_wo.pop("_per_asset_roas", [])
    per_asset_wi = cons_wi.pop("_per_asset_roas", [])

    cons_tiers = []
    for mult in BUDGET_TIER_MULTS:
        tb = round(eff_daily_budget * mult, 2)
        tw_o, tw_i = _aggregate_consolidated(
            creative_models=creative_models,
            weights=weights,
            daily_budget=tb,
            horizon_days=horizon_days,
            diversity_cushion=diversity_cushion,
            opt_mult=opt_mult,
            opt_decay_mult=opt_decay_mult,
            be=be,
        )
        tw_o.pop("_per_asset_roas", None)
        tw_i.pop("_per_asset_roas", None)
        cons_tiers.append({
            "mult": mult,
            "label": f"{mult:g}x",
            "daily_budget": tb,
            "total_spend": tw_i["total_spend"],
            "without_opt": {"roas": tw_o["roas"], "revenue": tw_o["total_revenue"], "gp": tw_o["total_gp"]},
            "with_opt": {"roas": tw_i["roas"], "revenue": tw_i["total_revenue"], "gp": tw_i["total_gp"]},
            "delta": _trajectory_delta(tw_o, tw_i),
        })

    spend_allocation = []
    for i, (m, wt) in enumerate(zip(creative_models, weights)):
        alloc_d = round(eff_daily_budget * wt, 2)
        entry = {
            "index": m["index"],
            "id": creatives_out[i]["id"],
            "name": m["name"],
            "aspect_ratio": m["aspect_ratio"],
            "angle": m["angle"],
            "bucket": m["bucket"],
            "weight": round(wt, 4),
            "share_pct": round(wt * 100.0, 1),
            "daily_spend": alloc_d,
            "total_spend": round(alloc_d * horizon_days, 2),
            "without_opt_roas": round(per_asset_wo[i], 3) if i < len(per_asset_wo) else creatives_out[i]["without_opt"]["roas"],
            "with_opt_roas": round(per_asset_wi[i], 3) if i < len(per_asset_wi) else creatives_out[i]["with_opt"]["roas"],
        }
        spend_allocation.append(entry)
        creatives_out[i]["campaign_spend_share_pct"] = entry["share_pct"]
    spend_allocation.sort(key=lambda x: -x["weight"])

    w_arr = np.asarray(weights, dtype=np.float64)
    avg_decay = float(np.sum([m["decay_lambda"] * wt for m, wt in zip(creative_models, weights)])) * diversity_cushion
    cons_bucket = _predict_bucket(
        cons_wi["roas"],
        cons_wi["w1_roas"],
        cons_wi["day_end_roas"],
        be,
        avg_decay * opt_decay_mult,
    )
    cons_bucket_wo = _predict_bucket(
        cons_wo["roas"],
        cons_wo["w1_roas"],
        cons_wo["day_end_roas"],
        be,
        avg_decay,
    )
    cons_coords = {}
    for sp_key in ("sem", "perf", "joint"):
        mat = np.array([m["coords"][sp_key] for m in creative_models], dtype=np.float64)
        c = np.sum(mat * w_arr[:, None], axis=0)
        cons_coords[sp_key] = [round(float(_clamp(x, -1.25, 1.25)), 4) for x in c]

    consolidated = {
        "n_creatives": len(creatives_out),
        "n_distinct_angles": n_distinct_angles,
        "n_distinct_aspects": n_distinct_aspects,
        "diversity_fatigue_cushion": round(diversity_cushion, 4),
        "bucket": cons_bucket,
        "bucket_label": BUCKETS[cons_bucket]["label"],
        "bucket_without_opt": cons_bucket_wo,
        "coords": cons_coords,
        "without_opt": cons_wo,
        "with_opt": cons_wi,
        "delta": _trajectory_delta(cons_wo, cons_wi),
        "budget_tiers": cons_tiers,
        "spend_allocation": spend_allocation,
    }

    default_name = (
        f"Uploaded Creative: {Path(scans[0]['name']).stem}"
        if len(scans) == 1
        else f"Uploaded Campaign ({len(scans)} creatives)"
    )

    return {
        "meta": {
            "cutoff_date": meta.get("cutoff_date"),
            "breakeven_roas": round(be, 3),
            "baseline_roas": round(baseline_roas, 3),
            "pooled_b": round(pooled_b, 3),
            "embedding_mode": meta.get("embedding_mode"),
            "objective": objective,
            "n_creatives": len(creatives_out),
            "n_historical_ads": meta.get("n_ads", 0),
            "buckets": BUCKETS,
        },
        "campaign_name": _clean_str(campaign_name) or default_name,
        "daily_budget": round(eff_daily_budget, 2),
        "horizon_days": horizon_days,
        "optimization_plan": opt_plan,
        "creatives": creatives_out,
        "consolidated": consolidated,
    }


# ------------------------------------------------------------------ 4. Safe Sample Creative Lister

def list_sample_creatives(root: str | Path | None = None, max_files: int = 16) -> list[dict[str, Any]]:
    """Safely list (read-only metadata) the image/video files in the brand's own inputs/new_creatives/ folder.
    Never ~/Downloads: that listed other brands' files, and a file from outside the brand is refused anyway."""
    dl_dir = Path(root or ".") / "inputs" / "new_creatives"
    if not dl_dir.is_dir():
        return []

    cap = max(1, min(int(max_files or 16), 64))
    candidates: list[tuple[float, Path, int]] = []
    try:
        for entry in dl_dir.iterdir():
            if not entry.is_file():
                continue
            ext = entry.suffix.lower()
            if ext not in MEDIA_EXTS:
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_size <= 0:
                continue
            candidates.append((st.st_mtime, entry, int(st.st_size)))
    except OSError:
        return []

    # Most recently modified media files first
    candidates.sort(key=lambda t: -t[0])

    out: list[dict[str, Any]] = []
    for mtime, path, size_bytes in candidates[:cap]:
        ext = path.suffix.lower()
        fmt = "video" if ext in VID_EXTS else "image"
        w = h = None
        try:
            read_lim = 262144 if fmt == "video" else 131072
            with path.open("rb") as fh:
                head = fh.read(read_lim)
            w, h = _detect_dims_from_bytes(head, fmt)
            if fmt == "image" and w is None and size_bytes <= 10 * 1024 * 1024:
                w, h = _image_dims(path.read_bytes())
        except OSError:
            pass

        aspect_hint = _aspect_from_dims(w, h, name=path.name, fmt=fmt)
        rec_placement, _ = _placement_for_aspect(aspect_hint)
        out.append({
            "name": path.name,
            "path": str(path),
            "size_kb": round(size_bytes / 1024.0, 1),
            "ext": ext,
            "format": fmt,
            "width": w,
            "height": h,
            "aspect_hint": aspect_hint,
            "recommended_placement": rec_placement,
            "modified_at": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        })
    return out
