"""Creative Desk engine (PRD-02: Static Ads Studio, 6-Stage Video Pipeline & Influencers).

Persists brand-scoped state atomically under `<root>/outputs/creative_desk/`:
  - static_studio.json       Static ad batches & per-slot concepts + render metadata
  - video/<project_id>.json  6-stage video pipeline projects
  - avatars.json + avatars/  Custom uploaded creator/avatar reference images
  - influencers.json         Discovered creators, style/product analyses, deals & contracts
  - launch_handoffs.json     Staged creative bundles handed off to Launch Studio
  - media/                   Rendered PNG images & MP4 video clips

Hard rules:
  - Brand Wall: zero hardcoded client names, domains, or slugs.
  - Zero Em Dashes: all generated prompts, scripts, briefs, and copy strip \\u2014.
  - No Unapproved Live Mutations: external APIs run only on explicit render/discover/analyze calls
    and support test-injectable `fetcher` callbacks.
"""

from __future__ import annotations

import base64
import hashlib
import html as _html
import inspect
import json
import math
import os
import re
import secrets
import shutil
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

from core import env_util
from core.engine import brand_brain

EM_DASH = "\u2014"

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ALLOWED_MEDIA_EXTS = ALLOWED_IMAGE_EXTS | {".svg", ".mp4", ".mov", ".webm"}

STATIC_MODES = ("static_sprint", "recreate_winner", "pdp_factory", "photoshoot")
AWARENESS_STAGES = ("Unaware", "Problem Aware", "Solution Aware", "Product Aware", "Most Aware")

STATIC_LAYOUTS: tuple[dict[str, str], ...] = (
    {
        "id": "us_vs_them",
        "name": "US vs Them",
        "aspect_ratio": "4:5",
        "lever": "Credibility / Binary Contrast",
        "composition": "Vertical 50/50 split comparison card with muted grey competitor side and warm brand-colored hero side, clean check/cross icon rows, and product corner callout.",
    },
    {
        "id": "sticky_note",
        "name": "Sticky Note",
        "aspect_ratio": "4:5",
        "lever": "Credibility / Native Anti-Ad",
        "composition": "Overhead tactile desk surface with a crisp handwritten-style sticky note or founder memo taped beside the real product, raw natural lighting, zero glossy ad polish.",
    },
    {
        "id": "bento_benefits",
        "name": "Bento Benefits",
        "aspect_ratio": "4:5",
        "lever": "Embodied Recognition / Proof",
        "composition": "Modular 2x3 editorial bento grid framing the product at center-left with 4 high-contrast benefit tiles, specific numeric proof badges, and two-tone headline band at top.",
    },
    {
        "id": "before_after",
        "name": "Before/After",
        "aspect_ratio": "4:5",
        "lever": "Embodied Recognition",
        "composition": "Macro edge-bleeding split frame contrasting the everyday frustration state on the left with the calm resolved outcome on the right, minimal directional labels, product badge bottom-right.",
    },
    {
        "id": "social_proof",
        "name": "Social Proof",
        "aspect_ratio": "4:5",
        "lever": "Credibility / Proof",
        "composition": "In-use lifestyle crop bleeding to edges with a high-contrast review card overlay, verified star rating pill, verbatim buyer quote, and subtle corner product lockup.",
    },
    {
        "id": "bold_offer",
        "name": "Bold Offer",
        "aspect_ratio": "4:5",
        "lever": "Impossible / Pattern Interrupt",
        "composition": "Oversized typographic top band with two-tone problem headline, close-up product hero angled bottom-center, and crisp CTA offer pill container anchored at base.",
    },
)

PDP_12_SLOTS: tuple[dict[str, str], ...] = (
    {"slot": 1, "type": "Hero Studio Anchor", "aspect_ratio": "4:5", "goal": "Immediate product clarity, exact colorway, clean shadow depth, zero clutter."},
    {"slot": 2, "type": "Primary Mechanism Callouts", "aspect_ratio": "4:5", "goal": "Answer the #1 buyer objection with 3 crisp pointer lines and spec callouts."},
    {"slot": 3, "type": "Materials & Build Breakdown", "aspect_ratio": "4:5", "goal": "Macro close-up highlighting material grade, texture, and finish accuracy."},
    {"slot": 4, "type": "Us vs Generic Alternatives", "aspect_ratio": "4:5", "goal": "Side-by-side comparison table vs unbranded generic stand-in."},
    {"slot": 5, "type": "How It Works (3-Step)", "aspect_ratio": "1:1", "goal": "Numbered 1-2-3 visual routine showing effortless daily usage."},
    {"slot": 6, "type": "Dimensions & In-Hand Scale", "aspect_ratio": "4:5", "goal": "Exact size/weight callouts with real-hand reference so size never surprises."},
    {"slot": 7, "type": "Lifestyle In-Use Scene", "aspect_ratio": "4:5", "goal": "Natural home/daily environment showing the product actively used."},
    {"slot": 8, "type": "Verified Customer Proof", "aspect_ratio": "4:5", "goal": "Real review quote card paired with authentic product context (no fake portraits)."},
    {"slot": 9, "type": "Craft & Safety Standards", "aspect_ratio": "1:1", "goal": "Clean badge grid highlighting verified testing, care, and durability specs."},
    {"slot": 10, "type": "Unboxing & What's Included", "aspect_ratio": "4:5", "goal": "Flatlay of outer packaging, protective inserts, and every included item."},
    {"slot": 11, "type": "Objection & Care FAQ Card", "aspect_ratio": "1:1", "goal": "Top 3 pre-purchase questions answered concisely with clean iconography."},
    {"slot": 12, "type": "Bundle & Gift Value Frame", "aspect_ratio": "4:5", "goal": "Full set/gift presentation highlighting value and transit protection guarantee."},
)

PHOTOSHOOT_CONCEPTS: tuple[dict[str, str], ...] = (
    {"name": "Morning Window Hero", "shot_type": "lifestyle", "setting": "Sunlit kitchen or wooden table with soft morning window shadows"},
    {"name": "Macro Material Detail", "shot_type": "studio", "setting": "Extreme macro close-up showing texture, surface finish, and edges"},
    {"name": "In-Hand Scale Portrait", "shot_type": "in_use", "setting": "Natural hand holding the exact product in real-world scale"},
    {"name": "Minimal Pedestal Editorial", "shot_type": "studio", "setting": "Architectural matte stone plinth lit with soft directional studio light"},
    {"name": "Active Ritual Motion", "shot_type": "in_use", "setting": "Mid-action everyday routine shot with natural depth and realistic lighting"},
    {"name": "Flatlay Ecosystem Pair", "shot_type": "lifestyle", "setting": "Overhead flatlay alongside complementary daily ritual objects"},
    {"name": "Warm Golden Rim Mood", "shot_type": "lifestyle", "setting": "Late-afternoon golden side light casting long soft shadows across textured linen"},
    {"name": "Monochrome Brand Palette", "shot_type": "studio", "setting": "Tonal backdrop matched directly to primary brand hex swatch"},
    {"name": "Gift Unboxing Reveal", "shot_type": "lifestyle", "setting": "Open transit/gift box revealing nestled product and clean tissue wrap"},
    {"name": "Countertop Corner Anchor", "shot_type": "no_people", "setting": "Real home surface with organic props softly blurred in background"},
    {"name": "Avatar Environment Match", "shot_type": "modeled_product", "setting": "Core buyer persona environment with casual authentic wardrobe"},
    {"name": "Crisp White Packshot Plus", "shot_type": "studio", "setting": "Clean e-commerce packshot with natural contact shadow and subtle reflection"},
    {"name": "Evening Wind-Down Scene", "shot_type": "lifestyle", "setting": "Warm ambient lamp light in a calm lived-in room"},
    {"name": "Craft Workshop Origin", "shot_type": "lifestyle", "setting": "Tactile studio bench with raw material cues and tools out of focus"},
    {"name": "Dual-Angle Hero Set", "shot_type": "studio", "setting": "Two complementary angles composed together showing front and side profile"},
)

VIDEO_STYLE_PRESETS: dict[str, dict] = {
    "ugc": {
        "id": "ugc",
        "label": "Realistic AI UGC",
        "tagline": "iPhone handheld creator clip with native lipsync dialogue and natural room acoustics.",
        "visual_bible": (
            "iPhone handheld 9:16 vertical footage, real human skin with natural texture and visible pores, "
            "window or natural indoor light, authentic lived-in home background, casual everyday wardrobe, slight natural camera shake."
        ),
        "camera_rules": "Eye-level selfie or handheld prop-cam framing, phone camera depth of field, zero studio crane/dolly moves.",
        "lighting_rules": "Soft directional window light or warm household practical light, zero artificial studio rim glow.",
        "audio_rules": "Native conversational speech with contractions and natural pauses, matched room tone, plus one diegetic product ASMR beat.",
        "negative_prompt": "3D render, cartoon, animation, airbrushed plastic skin, waxy face, studio polish, watermarks, text overlays",
        "banned_words": ["cinematic", "ARRI", "RED", "anamorphic", "bokeh", "epic", "game-changer", "revolutionary"],
        "aspect_ratio": "9:16",
    },
    "photorealistic": {
        "id": "photorealistic",
        "label": "Brand Film",
        "tagline": "Editorial 35mm live-action brand spot highlighting tactile product craft.",
        "visual_bible": (
            "Full-frame 35mm documentary photography aesthetic, true-to-life material textures, "
            "natural color rendition anchored to brand hex palette, deliberate framing."
        ),
        "camera_rules": "Slow controlled push-in and macro detail cutaways, crisp subject isolation, clean rule-of-thirds composition.",
        "lighting_rules": "Soft diffused natural key light with gentle bounce fill and rich surface highlights.",
        "audio_rules": "Warm grounded narrator voiceover paired with clean foley sound design and understated acoustic bed.",
        "negative_prompt": "cartoon, plastic texture, distorted labels, low-resolution compression, harsh neon artifacts",
        "banned_words": ["revolutionary", "miracle"],
        "aspect_ratio": "9:16",
    },
    "animation_pixar": {
        "id": "animation_pixar",
        "label": "Talking Object (3D)",
        "tagline": "Pixar-style anthropomorphized product character delivering an emotional first-person arc.",
        "visual_bible": (
            "Pixar 3D animated film aesthetic, soft global illumination, tactile material shaders, "
            "expressive anthropomorphized product with animated eyes, arched eyebrows, expressive mouth, and tiny gesture limbs."
        ),
        "camera_rules": "Low character-level framing, dynamic facial reaction close-ups, cinematic depth of field focused on character eyes.",
        "lighting_rules": "Warm golden side-light or moody emotional contrast rim light tailored to the scene beat.",
        "audio_rules": "Distinctive character voice performance with tight comedic or earnest timing and expressive foley pops.",
        "negative_prompt": "lifeless static object, uncanny human teeth, flat 2D clip art, blurry textures",
        "banned_words": ["revolutionary"],
        "aspect_ratio": "9:16",
    },
    "podcast": {
        "id": "podcast",
        "label": "Fake Podcast Ad",
        "tagline": "Two-person candid podcast clip where product insight lands naturally mid-conversation.",
        "visual_bible": (
            "Candid documentary podcast studio photography, natural skin texture with visible pores, "
            "two visually distinct hosts/guests locked to camera-left and camera-right with desktop boom mics and acoustic wall panels."
        ),
        "camera_rules": "Locked two-shot alternating with tight single reaction close-ups, 35mm full-frame look, max ~4 lines per 15s segment.",
        "lighting_rules": "Warm tungsten studio key with subtle colored practical lamp in background.",
        "audio_rules": "Natural overlapping conversational cadence, candid studio mic proximity, soft room tone, B-roll cutaways for product proof.",
        "negative_prompt": "sameface twins, plastic AI skin, swapped seating sides, garbled mic logos",
        "banned_words": ["game-changer", "unlock"],
        "aspect_ratio": "9:16",
    },
    "claymation": {
        "id": "claymation",
        "label": "Claymation",
        "tagline": "Tactile matte plasticine stop-motion diorama with bold visual metaphors.",
        "visual_bible": (
            "Matte plasticine clay throughout, studio-quality craftsmanship with subtle sculpting tool marks, "
            "soft rounded geometry, small tabletop diorama feel, slight subsurface warmth in every clay surface."
        ),
        "camera_rules": "Macro lens feel with shallow depth of field, vertical 9:16 framing, stop-motion 12fps tactile cadence, Problem muted palette shifting to warm pastel Solution.",
        "lighting_rules": "Soft diffused tabletop studio lighting with a gentle rim light outlining clay silhouettes.",
        "audio_rules": "Tactile clay squishes, wooden tabletop taps, warm playful or earnest narration.",
        "negative_prompt": "amateur clay, messy fingerprints, crude sculpting, real-world materials, photorealism, glass realism, flat lighting, CGI look, overly glossy plastic",
        "banned_words": ["photorealistic"],
        "aspect_ratio": "9:16",
    },
    "comic_book": {
        "id": "comic_book",
        "label": "Comic Book Page",
        "tagline": "Photoreal desk & turning page framing animated 2D ink panels that resolve to real product.",
        "visual_bible": (
            "Photoreal artist workstation (copic markers, graphite pencils, steel ruler) and photoreal human hand turning pages, "
            "paired with stylized indie 2D comic ink panels inside the printed page with bold black outlines, flat cel-shading, halftone dots, and aged cream newsprint."
        ),
        "camera_rules": "Fast fluid macro drone flyover across workstation decelerating into panel push-ins, gutter-break payoff, final push-through into photoreal product.",
        "lighting_rules": "Warm overhead desk lamp casting soft paper shadow across photoreal desk.",
        "audio_rules": "Room tone and crisp paper-turn whip as score until payoff beat, where minimal beat opens into real room ambience.",
        "negative_prompt": "blended 3D/ink confusion, smeared lettering, extra fingers on page-turning hand",
        "banned_words": ["breathtaking", "seamlessly"],
        "aspect_ratio": "9:16",
    },
    "cgi_doc": {
        "id": "cgi_doc",
        "label": "Mechanism Mini-Doc",
        "tagline": "Educational 3D mini-documentary teaching a surprising mechanism before revealing the product.",
        "visual_bible": (
            "Semi-realistic 3D CGI educational documentary renders, clean anatomical or material cross-sections, "
            "bold Hormozi-style centered captions, high-contrast scientific demonstration visuals."
        ),
        "camera_rules": "Fast-paced 2.5-3.5s visual cuts matching 7-beat narrative (Hook, Negation Pivot, Mechanism, Villain, Proof, Product Reveal at 75%, Visual Bookend).",
        "lighting_rules": "Clean high-contrast studio/scientific render lighting isolating the core mechanism.",
        "audio_rules": "Crisp documentary narrator voice at ~150 WPM, subtle whooshes on cross-section cuts, clean impact thump on product reveal.",
        "negative_prompt": "messy text clutter, low-contrast muddy shadows, slow static talking head",
        "banned_words": ["might", "could potentially"],
        "aspect_ratio": "9:16",
    },
}

DEAL_STATUSES = ("discovered", "shortlisted", "outreach_sent", "contracted", "filmed", "live")


_OWNER_NOTE_RE = re.compile(r"\s*\[(?:owner|source|verify|cited)\s*:[^\]]*\]", re.I)


def _clean_text(val) -> str:
    s = brand_brain.strip_em_dashes(str(val or ""))
    s = _OWNER_NOTE_RE.sub("", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _short_phrase(val: str, max_words: int = 16) -> str:
    s = _clean_text(val)
    words = s.split()
    if len(words) <= max_words:
        return s
    return " ".join(words[:max_words]).rstrip(",.;:")


def _clean_obj(obj):
    if isinstance(obj, str):
        return _clean_text(obj)
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _desk_dir(root: Path) -> Path:
    p = Path(root) / "outputs" / "creative_desk"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _media_dir(root: Path) -> Path:
    p = _desk_dir(root) / "media"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _video_dir(root: Path) -> Path:
    p = _desk_dir(root) / "video"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _avatars_dir(root: Path) -> Path:
    p = _desk_dir(root) / "avatars"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _read_json(path: Path, default):
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data
        except (OSError, ValueError):
            pass
    return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = _clean_obj(data)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(3)}"


def _safe_slug(text: str, fallback: str = "item") -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", str(text or "")).strip("_")[:48]
    return s or fallback


def resolve_safe_media_path(root: Path, rel_path: str) -> Path:
    """Resolve a relative path strictly inside outputs/creative_desk/ (rejects traversal)."""
    raw = str(rel_path or "").strip()
    if not raw or "\x00" in raw or raw.startswith(("/", "\\")) or ":" in raw:
        raise ValueError("Invalid media path")
    norm = raw.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError("Path traversal rejected")

    base = _desk_dir(root).resolve()
    target = (base / "/".join(parts)).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise ValueError("Media path escapes outputs/creative_desk directory") from exc

    if not target.is_file():
        raise ValueError(f"Media file not found: {raw}")
    if target.suffix.lower() not in ALLOWED_MEDIA_EXTS:
        raise ValueError(f"Unsupported media extension: {target.suffix}")
    return target


def _media_mime(path: Path) -> str:
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".svg": "image/svg+xml",
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
    }.get(path.suffix.lower(), "application/octet-stream")


# ------------------------------------------------------------------ HTTP / Adapter Helpers

def _call_fetcher(fetcher, url: str, payload: dict | None = None, headers: dict | None = None, method: str = "POST") -> tuple[int, bytes, str]:
    headers = dict(headers or {})
    if fetcher is None:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        if data is not None and "Content-Type" not in headers:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                return status, resp.read(), ctype
        except urllib.error.HTTPError as exc:
            return int(exc.code or 500), exc.read() if hasattr(exc, "read") else str(exc).encode("utf-8"), "application/json"
        except Exception as exc:  # noqa: BLE001
            return 0, str(exc).encode("utf-8"), "text/plain"

    try:
        sig = inspect.signature(fetcher)
        params = list(sig.parameters.values())
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
        pos_count = sum(1 for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD))
        has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        if has_var_kw:
            res = fetcher(url, payload=payload, headers=headers, method=method) if pos_count <= 1 else fetcher(url, payload, headers, method=method)
        elif has_var_pos or pos_count >= 3:
            res = fetcher(url, payload, headers)
        elif pos_count == 2:
            res = fetcher(url, payload)
        else:
            res = fetcher(url)
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc).encode("utf-8"), "text/plain"

    if res is None:
        return 404, b"", ""
    if isinstance(res, tuple):
        status = int(res[0] or 200)
        body = res[1] if len(res) >= 2 else b""
        ctype = str(res[2] or "") if len(res) >= 3 else ""
        if isinstance(body, (dict, list)):
            return status, json.dumps(body).encode("utf-8"), ctype or "application/json"
        if isinstance(body, str):
            return status, body.encode("utf-8"), ctype or "text/plain"
        return status, bytes(body or b""), ctype
    if isinstance(res, (dict, list)):
        return 200, json.dumps(res).encode("utf-8"), "application/json"
    if isinstance(res, bytes):
        return 200, res, "application/octet-stream"
    if isinstance(res, str):
        return 200, res.encode("utf-8"), "text/plain"
    return 0, b"", "unsupported fetcher return"


# ------------------------------------------------------------------ Brand Brain Context Extraction

def _pick_product(ctx: dict, product_name: str | None = None) -> dict:
    products = ctx.get("products") or {}
    catalog = products.get("catalog") or []
    hero_name = str(products.get("hero_product") or ctx.get("hero_product") or "").strip()

    if product_name:
        target = product_name.strip().lower()
        for p in catalog:
            if p.get("name", "").strip().lower() == target or target in p.get("name", "").strip().lower():
                return p
        return {
            "name": _clean_text(product_name),
            "price": "",
            "url": ctx.get("store_url") or "",
            "what_it_is": _clean_text(product_name),
            "key_features": ", ".join((ctx.get("usps") or [])[:2]),
            "who_buys": (ctx.get("avatars") or [{}])[0].get("name", "Core buyers"),
            "core_benefit": (ctx.get("usps") or ["Reliable everyday performance"])[0],
            "positioning_angle": (ctx.get("key_phrases") or ["Built for everyday use"])[0],
        }

    if hero_name:
        for p in catalog:
            if p.get("name", "").strip().lower() == hero_name.lower():
                return p
    if catalog:
        return catalog[0]
    return {
        "name": hero_name or f"{ctx.get('brand_name') or 'Brand'} Core Product",
        "price": products.get("price_range") or "",
        "url": ctx.get("store_url") or "",
        "what_it_is": (ctx.get("diagnosis") or {}).get("about") or "Flagship DTC product",
        "key_features": ", ".join((ctx.get("usps") or [])[:2]),
        "who_buys": (ctx.get("avatars") or [{}])[0].get("name", "Core buyers"),
        "core_benefit": (ctx.get("usps") or ["Proven everyday quality"])[0],
        "positioning_angle": (ctx.get("key_phrases") or ["Built to perform daily"])[0],
    }


def _pick_avatar(ctx: dict, avatar_name: str | None = None) -> dict:
    avatars = ctx.get("avatars") or []
    if avatar_name:
        target = avatar_name.strip().lower()
        for av in avatars:
            if av.get("name", "").strip().lower() == target or target in av.get("name", "").strip().lower():
                return av
        return {
            "name": _clean_text(avatar_name),
            "role": "Target buyer segment",
            "pain_points": ["Tired of low-grade alternatives that fall short"],
            "emotional_driver": "Confidence in a reliable daily upgrade",
            "objections": [{"objection": "Will this actually work as promised?", "rebuttal": "Backed by verified craft and customer proof."}],
            "tone": (ctx.get("voice") or {}).get("personality") or "Clear, candid, grounded",
            "hooks": ctx.get("key_phrases") or ["Built to hold up daily"],
        }
    if avatars:
        return avatars[0]
    return {
        "name": "Core Buyer",
        "role": "Primary store customer",
        "pain_points": ["Disappointed by generic low-durability alternatives"],
        "emotional_driver": "Calm confidence in daily routine",
        "objections": [{"objection": "Is it worth the price?", "rebuttal": "Verified quality built to last"}],
        "tone": (ctx.get("voice") or {}).get("personality") or "Clear, trustworthy, direct",
        "hooks": ctx.get("key_phrases") or ["Built for real daily use"],
    }


def _brand_palette(ctx: dict) -> list[dict[str, str]]:
    colors = ctx.get("colors") or []
    out = []
    for c in colors:
        hx = str(c.get("hex") or "").strip()
        if hx:
            out.append({"name": _clean_text(c.get("name") or hx), "hex": hx.upper(), "role": _clean_text(c.get("role") or "Brand color")})
    if not out:
        out = [
            {"name": "Brand Primary", "hex": "#111318", "role": "Primary ink"},
            {"name": "Brand Accent", "hex": "#5B67E0", "role": "Accent"},
            {"name": "Warm Surface", "hex": "#F6F7F9", "role": "Background"},
        ]
    return out


def _brand_guardrails_split(ctx: dict) -> dict[str, list[str]]:
    raw = [str(x) for x in (ctx.get("guardrails") or [])]
    banned: list[str] = []
    must_use: list[str] = []
    for g in raw:
        gl = g.lower()
        if "never" in gl or "avoid" in gl or "don't" in gl or "banned" in gl:
            banned.append(_clean_text(g))
        elif "always" in gl or "must" in gl or "include" in gl:
            must_use.append(_clean_text(g))
        else:
            must_use.append(_clean_text(g))
    for d in ((ctx.get("voice") or {}).get("donts") or []):
        txt = _clean_text(d)
        if txt and txt not in banned:
            banned.append(txt)
    if not any("em dash" in b.lower() for b in banned):
        banned.append("Never use em dashes in any copy")
    return {"banned": banned, "must_use": must_use}


def _match_assets_for_product(root: Path, product_name: str) -> list[dict]:
    idx = brand_brain.sync_assets_index(root)
    products = idx.get("products") or []
    if not products:
        return []
    toks = {w for w in re.findall(r"[a-z0-9]+", str(product_name or "").lower()) if len(w) >= 3}
    matched: list[dict] = []
    fallback: list[dict] = []
    for grp in products:
        gname = str(grp.get("name") or "").lower()
        imgs = grp.get("images") or []
        for im in imgs:
            entry = {
                "product_folder": grp.get("name"),
                "path": im.get("path"),
                "name": im.get("name"),
                "url": f"/api/desk/brandbrain/asset?path={urllib.parse.quote(str(im.get('path') or ''))}",
            }
            fallback.append(entry)
            if toks and any(t in gname or t in str(im.get("name") or "").lower() for t in toks):
                matched.append(entry)
    return matched or fallback


def _historical_video_signals(root: Path) -> dict:
    """Safely pull historical winning video hooks/elements from warehouse & Creative Studio without failing if absent."""
    signals: dict = {"top_hooks": [], "winning_formats": [], "elements": [], "source": "brand_brain"}
    ca_path = Path(root) / "playbooks" / "creative_analysis.json"
    if ca_path.is_file():
        ca = _read_json(ca_path, {})
        syn = ca.get("synthesis") or {}
        for b in (syn.get("must_include_elements") or [])[:4]:
            el = _clean_text(b.get("element"))
            if el:
                signals["elements"].append(el)
        signals["source"] = "creative_analysis+brand_brain"

    db_path = Path(root) / "warehouse.duckdb"
    if db_path.is_file():
        try:
            import duckdb  # noqa: PLC0415
            con = duckdb.connect(str(db_path), read_only=True)
            try:
                tbls = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main'").fetchall()}
                if "meta_creatives" in tbls and "meta_daily_insights" in tbls:
                    rows = con.execute("""
                        SELECT COALESCE(MAX(c.ad_name), '') AS ad_name,
                               COALESCE(MAX(c.headline), '') AS headline,
                               COALESCE(MAX(c.format), '') AS fmt,
                               SUM(TRY_CAST(m.purchase_value AS DOUBLE)) / NULLIF(SUM(TRY_CAST(m.spend AS DOUBLE)), 0) AS roas
                        FROM main.meta_creatives c
                        JOIN main.meta_daily_insights m ON CAST(m.entity_id AS VARCHAR) = CAST(c.ad_id AS VARCHAR) AND m.level = 'ad'
                        WHERE LOWER(COALESCE(c.format, '')) LIKE '%video%' OR LOWER(COALESCE(c.format, '')) LIKE '%reel%'
                        GROUP BY c.ad_id
                        HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) > 0
                        ORDER BY roas DESC NULLS LAST
                        LIMIT 5
                    """).fetchall()
                    for ad_name, hl, fmt, roas in rows:
                        if hl:
                            signals["top_hooks"].append(_clean_text(hl))
                        if ad_name:
                            signals["winning_formats"].append(_clean_text(f"{ad_name} ({fmt}, {roas:.2f}x ROAS)" if roas else ad_name))
                    if rows:
                        signals["source"] = "warehouse+brand_brain"
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            pass
    return signals


# ================================================================== 1. STATIC ADS STUDIO

def _load_static_state(root: Path) -> dict:
    p = _desk_dir(root) / "static_studio.json"
    data = _read_json(p, {"batches": [], "items": [], "updated_at": None})
    if not isinstance(data, dict):
        data = {"batches": [], "items": [], "updated_at": None}
    data.setdefault("batches", [])
    data.setdefault("items", [])
    return data


def _save_static_state(root: Path, state: dict) -> dict:
    state["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "static_studio.json", state)
    return state


def get_static_state(root: Path) -> dict:
    root = Path(root)
    ctx = brand_brain.compile_context(root, "creative_static")
    st = _load_static_state(root)
    assets = brand_brain.sync_assets_index(root)
    env = env_util.load_env(root)
    return {
        "brand_name": ctx["brand_name"],
        "brain_hash": ctx["brain_hash"],
        "colors": _brand_palette(ctx),
        "guardrails": _brand_guardrails_split(ctx),
        "products": ctx["products"].get("catalog") or [],
        "hero_product": ctx["hero_product"],
        "avatars": ctx["avatars"] or [],
        "winning_ads": (ctx["winning_ads"] or {}).get("ads") or [],
        "assets": assets,
        "batches": st.get("batches") or [],
        "items": st.get("items") or [],
        "updated_at": st.get("updated_at"),
        "providers": {
            "gemini_imagen": bool(env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")),
            "openai_gpt_image": bool(env.get("OPENAI_API_KEY")),
        },
    }


def _static_copy_for_stage(
    stage: str,
    product: dict,
    avatar: dict,
    angle_text: str,
    usps: list[str],
    phrases: list[str],
    idx: int,
) -> tuple[str, str, str, str]:
    pname = _clean_text(product.get("name") or "Hero Product")
    pain = _clean_text((avatar.get("pain_points") or ["Everyday tools fail too soon"])[0])
    driver = _clean_text(avatar.get("emotional_driver") or "Reliable everyday confidence")
    benefit = _clean_text(product.get("core_benefit") or (usps[0] if usps else "Designed to hold up daily"))
    features = _clean_text(product.get("key_features") or (usps[1] if len(usps) > 1 else benefit))
    objection = (avatar.get("objections") or [{}])[0]
    obj_rebuttal = _clean_text(objection.get("rebuttal") or "Verified craft and straightforward guarantee")
    quote = _clean_text((avatar.get("quotes") or [f"Finally switched to {pname} and noticed the difference right away."])[0]).strip('"')
    focus = _clean_text(angle_text) or benefit

    if stage == "Unaware":
        hl = f"STILL PUTTING UP WITH {pain.upper()[:42]}?"
        sub = f"Why cheap options break down fast, and what changes with {features[:60]}."
        body = f"Most buyers blame themselves when routine gear disappoints. {focus}."
        cta = "See Why"
    elif stage == "Problem Aware":
        hl = f"TIRED OF {pain.upper()[:44]}?"
        sub = f"{benefit}. Built to solve the exact friction point without guesswork."
        body = f"{pname}: {focus}. {obj_rebuttal}."
        cta = "Fix It Today"
    elif stage == "Solution Aware":
        hl = f"COMPARE BEFORE YOU BUY: {pname.upper()[:34]}"
        sub = f"{features}. Engineered for {driver.lower()[:55]}."
        body = f"Unlike generic alternatives, {pname} delivers {benefit.lower()} from day one."
        cta = "Compare Specs"
    elif stage == "Product Aware":
        hl = f"{pname.upper()[:42]}: PROOF IN EVERY DETAIL"
        sub = f"{quote[:88]}"
        body = f"{obj_rebuttal}. {focus}."
        cta = "Shop Now"
    else:  # Most Aware
        price_str = f" ({product['price']})" if product.get("price") else ""
        phrase = _clean_text(phrases[idx % len(phrases)]) if phrases else f"Ready for {pname}"
        hl = f"{phrase.upper()[:42]}{price_str}"
        sub = f"{pname}: {benefit}. Protected by {obj_rebuttal.lower()[:55]}."
        body = f"Direct from our studio to your door. {focus}."
        cta = "Order Direct"

    return _clean_text(hl), _clean_text(sub), _clean_text(body), _clean_text(cta)


def _format_static_prompts(
    *,
    brand_name: str,
    product: dict,
    layout: dict,
    stage: str,
    headline: str,
    subhead: str,
    cta: str,
    colors: list[dict],
    typography: dict,
    guardrails: dict,
    ref_asset: dict | None,
    visual_dna: dict | None,
) -> tuple[str, str]:
    hex_str = ", ".join(f"{c['name']} ({c['hex']})" for c in colors[:4])
    head_font = _clean_text(typography.get("Headings") or "clean geometric sans")
    body_font = _clean_text(typography.get("Body") or "crisp modern sans")
    must_str = "; ".join(guardrails["must_use"][:3]) or "accurate product proportions"
    ban_str = "; ".join(guardrails["banned"][:3]) or "no em dashes, no unverified claims"
    pname = _clean_text(product.get("name") or "Product")
    pdesc = _clean_text(product.get("what_it_is") or pname)
    ref_note = f"Anchor strictly on reference product photo '{ref_asset['path']}' preserving exact shape, finish, and label." if ref_asset else f"Hero subject is {pname} ({pdesc})."
    dna_note = (
        f" Match winning visual DNA: {visual_dna.get('layout_grammar', '')}; {visual_dna.get('visual_cues', '')}."
        if visual_dna else ""
    )

    nano = _clean_text(
        f"[{layout['aspect_ratio']} Paid Social Static | {brand_name} | {layout['name']} | {stage}] "
        f"{ref_note} Composition: {layout['composition']}{dna_note} "
        f"Color Palette: {hex_str}. Typography system: two-tone {head_font} headline container reading \"{headline}\" "
        f"with clean {body_font} subhead \"{subhead}\" and solid pill CTA \"{cta}\". "
        f"Brand rules: {must_str}. Avoid: {ban_str}. Zero em dashes, crisp photoreal product fidelity, no garbled text."
    )
    gpt_img = _clean_text(
        f"Create a high-converting {layout['aspect_ratio']} D2C static advertisement image for {brand_name} featuring {pname}. "
        f"Visual style and layout: {layout['name']} ({layout['composition']}). {ref_note}{dna_note} "
        f"Use exact brand hex palette: {hex_str}. "
        f"Place a structured text container in {head_font} with headline '{headline}', subhead '{subhead}', and CTA badge '{cta}'. "
        f"Mandatory rules: {must_str}. Negative constraints: {ban_str}, no distorted logos, no extra fingers, no em dashes."
    )
    return nano, gpt_img


def generate_static_batch(
    root: Path,
    mode: str = "static_sprint",
    count: int | None = None,
    product: str | None = None,
    avatar: str | None = None,
    angle: str = "",
    reference_id: str | None = None,
    idea_payload: dict | None = None,
    use_ai: bool = True,
) -> dict:
    """Generate a Brand-Brain-grounded batch of static ad concepts across 4 workflows."""
    root = Path(root)
    norm_mode = str(mode or "static_sprint").strip().lower()
    alias = {
        "sprint": "static_sprint",
        "generate-50": "static_sprint",
        "generate_50": "static_sprint",
        "recreate": "recreate_winner",
        "winner": "recreate_winner",
        "pdp": "pdp_factory",
        "pdp_12": "pdp_factory",
        "photo": "photoshoot",
        "photoshoot_factory": "photoshoot",
    }
    norm_mode = alias.get(norm_mode, norm_mode)
    if norm_mode not in STATIC_MODES:
        raise ValueError(f"Unsupported static mode '{mode}'. Choose one of: {', '.join(STATIC_MODES)}")

    if count is None:
        if norm_mode == "pdp_factory":
            target_count = 12
        elif norm_mode == "photoshoot":
            target_count = 12
        else:
            target_count = 10
    else:
        target_count = max(1, min(50, int(count)))

    ctx = brand_brain.compile_context(root, "creative_static")
    brand_name = _clean_text(ctx.get("brand_name") or Path(root).name)
    palette = _brand_palette(ctx)
    guardrails = _brand_guardrails_split(ctx)
    typography = (ctx.get("voice") or {}) if False else {}
    # Retrieve typography directly from parsed brand guidelines
    gl = brand_brain.parse_brand_guidelines(root)
    typography = gl.get("typography") or {}
    usps = [_clean_text(u) for u in (ctx.get("usps") or []) if _clean_text(u)]
    phrases = [_clean_text(p) for p in (ctx.get("key_phrases") or []) if _clean_text(p)]

    idea = idea_payload if isinstance(idea_payload, dict) else {}
    eff_product_name = product or idea.get("category_or_product") or idea.get("product")
    eff_avatar_name = avatar or ((idea.get("avatar") or {}).get("name") if isinstance(idea.get("avatar"), dict) else idea.get("avatar"))
    eff_angle = _clean_text(angle or idea.get("angle") or idea.get("one_line_hook") or "")

    prod = _pick_product(ctx, eff_product_name)
    av = _pick_avatar(ctx, eff_avatar_name)
    assets = _match_assets_for_product(root, prod["name"])

    batch_id = _new_id("sb")
    now = _now_iso()
    items: list[dict] = []

    winners = (ctx.get("winning_ads") or {}).get("ads") or []
    picked_winner = None
    if winners:
        if reference_id:
            ref_low = str(reference_id).strip().lower()
            picked_winner = next((w for w in winners if ref_low in str(w.get("title") or "").lower() or ref_low in str(w.get("hook") or "").lower()), winners[0])
        else:
            picked_winner = winners[0]

    for idx in range(target_count):
        ref_asset = assets[idx % len(assets)] if assets else None
        stage = AWARENESS_STAGES[idx % len(AWARENESS_STAGES)]
        visual_dna = None

        if norm_mode == "recreate_winner":
            win_src = winners[idx % len(winners)] if (winners and not reference_id) else (picked_winner or {})
            base_layout = STATIC_LAYOUTS[idx % len(STATIC_LAYOUTS)]
            visual_dna = {
                "source_ad": _clean_text(win_src.get("title") or reference_id or "Historical Winner"),
                "source_format": _clean_text(win_src.get("format") or "Static"),
                "source_hook": _clean_text(win_src.get("hook") or eff_angle or prod.get("positioning_angle") or ""),
                "layout_grammar": _clean_text(win_src.get("visual") or base_layout["composition"]),
                "why_worked": _clean_text(win_src.get("why_worked") or "High contrast focal hook + clear proof"),
                "visual_cues": _clean_text(win_src.get("takeaway") or "Lead with concrete detail and crisp headline block"),
            }
            layout = {
                "id": f"winner_dna_{base_layout['id']}",
                "name": f"Winner DNA: {base_layout['name']}",
                "aspect_ratio": base_layout["aspect_ratio"],
                "lever": base_layout["lever"],
                "composition": f"{visual_dna['layout_grammar']} adapted into {base_layout['name']} structure.",
            }
            hl, sub, body, cta = _static_copy_for_stage(stage, prod, av, eff_angle or visual_dna["source_hook"], usps, phrases, idx)
            if idx == 0 and visual_dna["source_hook"]:
                hl = _clean_text(visual_dna["source_hook"].upper())
        elif norm_mode == "pdp_factory":
            slot = PDP_12_SLOTS[idx % len(PDP_12_SLOTS)]
            layout = {
                "id": f"pdp_slot_{slot['slot']:02d}",
                "name": f"PDP {slot['slot']:02d}: {slot['type']}",
                "aspect_ratio": slot["aspect_ratio"],
                "lever": "PDP Conversion Slot",
                "composition": f"Two-layer PDP gallery frame ({slot['aspect_ratio']}). Photography layer anchored on real SKU; crisp HTML/CSS overlay text layer. {slot['goal']}",
            }
            stage = ("Product Aware", "Most Aware", "Solution Aware")[idx % 3]
            hl = _clean_text(f"{prod['name']}: {slot['type']}".upper()[:52])
            sub = _clean_text(slot["goal"])
            body = _clean_text(f"{prod.get('key_features') or prod.get('core_benefit')}. {eff_angle}".strip(". "))
            cta = "Gallery Frame"
        elif norm_mode == "photoshoot":
            shot = PHOTOSHOOT_CONCEPTS[idx % len(PHOTOSHOOT_CONCEPTS)]
            layout = {
                "id": f"shoot_{idx + 1:02d}_{shot['shot_type']}",
                "name": f"Shoot: {shot['name']}",
                "aspect_ratio": "4:5" if idx % 3 != 2 else "1:1",
                "lever": f"Photoshoot ({shot['shot_type']})",
                "composition": f"{shot['setting']}. Zero overlay text, pure campaign product photography anchored on real asset.",
            }
            stage = "Product Aware"
            hl = _clean_text(f"{shot['name']} - {prod['name']}")
            sub = _clean_text(f"Shot type: {shot['shot_type']} | {shot['setting']}")
            body = _clean_text(f"Reference asset: {ref_asset['path']}" if ref_asset else f"Product spec: {prod.get('what_it_is')}")
            cta = "Campaign Photo"
        else:
            # static_sprint
            layout = STATIC_LAYOUTS[idx % len(STATIC_LAYOUTS)]
            hl, sub, body, cta = _static_copy_for_stage(stage, prod, av, eff_angle, usps, phrases, idx)
            if idea and idx == 0 and idea.get("one_line_hook"):
                sub = _clean_text(idea["one_line_hook"])

        nano_p, gpt_p = _format_static_prompts(
            brand_name=brand_name,
            product=prod,
            layout=layout,
            stage=stage,
            headline=hl,
            subhead=sub,
            cta=cta,
            colors=palette,
            typography=typography,
            guardrails=guardrails,
            ref_asset=ref_asset,
            visual_dna=visual_dna,
        )

        item_id = _new_id("st")
        items.append(_clean_obj({
            "id": item_id,
            "batch_id": batch_id,
            "slot_number": idx + 1,
            "mode": norm_mode,
            "awareness_stage": stage,
            "layout_id": layout["id"],
            "layout_type": layout["name"],
            "scroll_stop_lever": layout["lever"],
            "aspect_ratio": layout["aspect_ratio"],
            "product": prod["name"],
            "avatar": av["name"],
            "angle": eff_angle or prod.get("positioning_angle") or "Core benefit",
            "headline": hl,
            "subhead": sub,
            "body_copy": body,
            "cta": cta,
            "colors": palette,
            "guardrails_applied": guardrails,
            "reference_asset": ref_asset,
            "visual_dna": visual_dna,
            "prompt_nano_banana": nano_p,
            "prompt_gpt_image": gpt_p,
            "brain_hash": ctx["brain_hash"],
            "render_status": "prompt_ready",
            "rendered_image_path": None,
            "rendered_image_url": None,
            "render_provider": None,
            "sent_to_launch": False,
            "launch_handoff_id": None,
            "created_at": now,
        }))

    batch = _clean_obj({
        "id": batch_id,
        "mode": norm_mode,
        "count": len(items),
        "product": prod["name"],
        "avatar": av["name"],
        "angle": eff_angle,
        "reference_id": reference_id,
        "idea_id": idea.get("id") if idea else None,
        "brain_hash": ctx["brain_hash"],
        "item_ids": [it["id"] for it in items],
        "created_at": now,
    })

    state = _load_static_state(root)
    state["batches"] = [batch, *(state.get("batches") or [])][:40]
    state["items"] = [*items, *(state.get("items") or [])][:250]
    _save_static_state(root, state)

    return {
        "ok": True,
        "batch": batch,
        "items": items,
        "brain_hash": ctx["brain_hash"],
    }


def _extract_image_bytes_from_response(provider: str, status: int, raw: bytes, ctype: str, fetcher=None) -> tuple[bytes | None, str]:
    if status < 200 or status >= 300:
        err_msg = raw.decode("utf-8", errors="replace")[:260]
        return None, f"{provider} HTTP {status}: {err_msg}"

    if raw.startswith(b"\x89PNG") or raw.startswith(b"\xff\xd8\xff") or "image/" in ctype:
        return raw, ""

    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None, f"{provider} returned non-JSON non-image response"

    # Gemini Imagen / predict response formats
    preds = parsed.get("predictions") or parsed.get("generatedImages") or []
    if preds and isinstance(preds[0], dict):
        b64 = preds[0].get("bytesBase64Encoded") or ((preds[0].get("image") or {}).get("imageBytes")) or preds[0].get("b64_json")
        if b64:
            return base64.b64decode(b64), ""

    # Gemini generateContent inlineData
    cands = parsed.get("candidates") or []
    for c in cands:
        for p in ((c.get("content") or {}).get("parts") or []):
            inline = p.get("inlineData") or p.get("inline_data") or {}
            if inline.get("data"):
                return base64.b64decode(inline["data"]), ""

    # OpenAI gpt-image-1 response
    data_list = parsed.get("data") or []
    if data_list and isinstance(data_list[0], dict):
        b64 = data_list[0].get("b64_json") or data_list[0].get("bytesBase64Encoded")
        if b64:
            return base64.b64decode(b64), ""
        img_url = data_list[0].get("url")
        if img_url:
            st2, raw2, ct2 = _call_fetcher(fetcher, img_url, payload=None, headers={}, method="GET")
            if 200 <= st2 < 300 and raw2:
                return raw2, ""

    return None, f"{provider} response did not contain image bytes"


def render_static_asset(root: Path, item_id: str, provider: str = "auto", fetcher=None) -> dict:
    """Render a static ad image using Gemini Imagen or OpenAI gpt-image-1 when keys exist; cleanly returns prompt+specs if offline."""
    root = Path(root)
    state = _load_static_state(root)
    items = state.get("items") or []
    item = next((x for x in items if x.get("id") == item_id), None)
    if not item:
        raise ValueError(f"Static item '{item_id}' not found")

    env = env_util.load_env(root)
    gem_key = (env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") or "").strip()
    oai_key = (env.get("OPENAI_API_KEY") or "").strip()

    req_prov = str(provider or "auto").strip().lower()
    chosen = None
    if req_prov in ("gemini", "imagen", "nano_banana", "nano_banana_pro"):
        chosen = "gemini" if gem_key else None
    elif req_prov in ("openai", "gpt_image", "gpt-image-1"):
        chosen = "openai" if oai_key else None
    else:
        if gem_key:
            chosen = "gemini"
        elif oai_key:
            chosen = "openai"

    prompts = {
        "nano_banana": item.get("prompt_nano_banana") or "",
        "gpt_image": item.get("prompt_gpt_image") or "",
    }
    specs = {
        "aspect_ratio": item.get("aspect_ratio") or "4:5",
        "colors": item.get("colors") or [],
        "layout_type": item.get("layout_type") or "",
    }

    if not chosen:
        return {
            "ok": False,
            "status": "prompt_only",
            "reason": "No GEMINI_API_KEY or OPENAI_API_KEY configured in .env. Prompt and layout specs are ready to copy.",
            "item": item,
            "prompts": prompts,
            "specs": specs,
        }

    if chosen == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict?key={urllib.parse.quote(gem_key)}"
        payload = {
            "instances": [{"prompt": prompts["nano_banana"]}],
            "parameters": {"sampleCount": 1, "aspectRatio": item.get("aspect_ratio") or "4:5"},
        }
        headers = {"Content-Type": "application/json"}
    else:
        url = "https://api.openai.com/v1/images/generations"
        ar = item.get("aspect_ratio") or "4:5"
        size = "1024x1536" if ar in ("4:5", "9:16", "3:4") else "1024x1024"
        payload = {
            "model": "gpt-image-1",
            "prompt": prompts["gpt_image"],
            "size": size,
            "n": 1,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {oai_key}"}

    status, raw, ctype = _call_fetcher(fetcher, url, payload=payload, headers=headers, method="POST")
    img_bytes, err = _extract_image_bytes_from_response(chosen, status, raw, ctype, fetcher=fetcher)

    if not img_bytes:
        item["render_status"] = "error"
        item["render_error"] = _clean_text(err)
        _save_static_state(root, state)
        return {
            "ok": False,
            "status": "error",
            "provider": chosen,
            "error": _clean_text(err),
            "item": item,
            "prompts": prompts,
            "specs": specs,
        }

    media_dir = _media_dir(root)
    fname = f"{_safe_slug(item_id, 'static')}.png"
    out_file = media_dir / fname
    out_file.write_bytes(img_bytes)

    rel_path = f"media/{fname}"
    media_url = f"/api/desk/creative/media?path={urllib.parse.quote(rel_path)}"
    item["render_status"] = "rendered"
    item["render_error"] = None
    item["render_provider"] = chosen
    item["rendered_image_path"] = rel_path
    item["rendered_image_url"] = media_url
    item["rendered_at"] = _now_iso()
    _save_static_state(root, state)

    return {
        "ok": True,
        "status": "rendered",
        "provider": chosen,
        "path": rel_path,
        "url": media_url,
        "item": item,
        "prompts": prompts,
        "specs": specs,
    }


def _stage_launch_bundle(
    root: Path,
    *,
    kind: str,
    title: str,
    product: str,
    primary_texts: list[str],
    headlines: list[str],
    media_paths: list[Path],
    brief_notes: str,
    source_ids: list[str],
    extra: dict | None = None,
) -> dict:
    root = Path(root)
    uploads_dir = root / "outputs" / "launch" / "uploads"
    drafts_dir = root / "outputs" / "launch" / "drafts"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    drafts_dir.mkdir(parents=True, exist_ok=True)

    staged_uploads: list[str] = []
    ads: list[dict] = []
    for idx, src in enumerate(media_paths, start=1):
        if not src.is_file():
            continue
        ext = src.suffix.lower() or ".png"
        up_name = f"cd_{datetime.now().strftime('%Y%m%d%H%M%S')}_{idx:02d}_{_safe_slug(src.stem, 'asset')}{ext}"
        up_name = re.sub(r"(?i)active", "actv", up_name)
        shutil.copy2(src, uploads_dir / up_name)
        staged_uploads.append(up_name)
        is_vid = ext in {".mp4", ".mov", ".webm"}
        ads.append({
            "source": "upload",
            "format": "individual",
            "upload": up_name,
            "name": _clean_text(f"{title} #{idx}")[:80],
            "kind": "video" if is_vid else "image",
            "aspect": "9:16" if is_vid else "4:5",
            "url": f"/api/desk/launch/upload?name={urllib.parse.quote(up_name)}",
            "primary_text": _clean_text(primary_texts[0] if primary_texts else brief_notes)[:800],
            "headline": _clean_text(headlines[min(idx - 1, len(headlines) - 1)] if headlines else title)[:40],
            "primary_texts": [_clean_text(t)[:800] for t in primary_texts[:5] if _clean_text(t)],
            "headlines": [_clean_text(h)[:40] for h in headlines[:5] if _clean_text(h)],
            "cta": "SHOP_NOW",
            "adset_indexes": [0],
        })

    draft_id = f"d{datetime.now().strftime('%Y%m%d%H%M%S')}{secrets.token_hex(2)}"
    draft_obj = _clean_obj({
        "id": draft_id,
        "status": "draft",
        "source": f"creative_desk:{kind}",
        "updated": _now_iso(),
        "campaign": {
            "objective": "OUTCOME_SALES",
            "budget_level": "CBO",
            "daily_budget": 1500,
            "stage": "TOF",
            "name": _clean_text(title or product or "Creative Desk Launch")[:80],
            "date": date.today().strftime("%d/%m"),
        },
        "adsets": [{
            "name": "Broad - All 18-65",
            "preset": "broad",
            "age_min": 18,
            "age_max": 65,
            "gender": "all",
            "placements": "advantage",
            "positions": [],
            "include": [],
            "exclusions": [],
        }],
        "ads": ads,
        "setup": {"optimization_goal": "OFFSITE_CONVERSIONS"},
        "creative_desk": {
            "kind": kind,
            "source_ids": source_ids,
            "primary_texts": [_clean_text(t) for t in primary_texts[:5]],
            "headlines": [_clean_text(h) for h in headlines[:5]],
            "brief_notes": _clean_text(brief_notes),
            **(extra or {}),
        },
    })
    _write_json(drafts_dir / f"{draft_id}.json", draft_obj)

    handoff_id = _new_id("lh")
    handoff = _clean_obj({
        "id": handoff_id,
        "kind": kind,
        "title": _clean_text(title),
        "product": _clean_text(product),
        "source_ids": source_ids,
        "draft_id": draft_id,
        "staged_uploads": staged_uploads,
        "primary_texts": [_clean_text(t) for t in primary_texts[:5]],
        "headlines": [_clean_text(h) for h in headlines[:5]],
        "brief_notes": _clean_text(brief_notes),
        "created_at": _now_iso(),
        **(extra or {}),
    })

    h_path = _desk_dir(root) / "launch_handoffs.json"
    h_data = _read_json(h_path, {"handoffs": []})
    h_data["handoffs"] = [handoff, *(h_data.get("handoffs") or [])][:100]
    _write_json(h_path, h_data)

    return {"handoff": handoff, "draft": draft_obj}


def send_static_to_launch(root: Path, item_ids: list[str] | str) -> dict:
    """Create a launch draft bundle in launch_handoffs.json + launch_studio draft and log Brand Brain change."""
    root = Path(root)
    if isinstance(item_ids, str):
        ids = [item_ids]
    else:
        ids = [str(x).strip() for x in (item_ids or []) if str(x).strip()]
    if not ids:
        raise ValueError("Select at least one static item to send to Launch")

    state = _load_static_state(root)
    by_id = {x.get("id"): x for x in (state.get("items") or [])}
    picked = [by_id[i] for i in ids if i in by_id]
    if not picked:
        raise ValueError("No matching static items found")

    media_paths: list[Path] = []
    for it in picked:
        rel = it.get("rendered_image_path")
        if rel:
            try:
                media_paths.append(resolve_safe_media_path(root, rel))
            except ValueError:
                pass

    primary_texts = [f"{it.get('headline', '')} - {it.get('subhead', '')} {it.get('body_copy', '')}".strip() for it in picked[:5]]
    headlines = [str(it.get("headline") or "")[:40] for it in picked[:5]]
    product = str(picked[0].get("product") or "")
    title = f"Static Batch ({len(picked)}x) - {product}" if product else f"Static Batch ({len(picked)}x)"
    brief_notes = "\n".join(
        f"- Slot {it.get('slot_number')}: [{it.get('layout_type')} | {it.get('awareness_stage')}] {it.get('headline')}"
        for it in picked[:10]
    )

    staged = _stage_launch_bundle(
        root,
        kind="static",
        title=title,
        product=product,
        primary_texts=primary_texts,
        headlines=headlines,
        media_paths=media_paths,
        brief_notes=brief_notes,
        source_ids=[it["id"] for it in picked],
        extra={"prompts": [{"id": it["id"], "nano_banana": it.get("prompt_nano_banana"), "gpt_image": it.get("prompt_gpt_image")} for it in picked]},
    )

    for it in picked:
        it["sent_to_launch"] = True
        it["launch_handoff_id"] = staged["handoff"]["id"]
    _save_static_state(root, state)

    brand_brain.log_recent_change(
        root,
        "Creative Handoff",
        f"Sent {len(picked)} static creative(s) for {product or 'brand'} to Launch Studio (draft {staged['draft']['id']})",
    )

    return {
        "ok": True,
        "handoff_id": staged["handoff"]["id"],
        "draft_id": staged["draft"]["id"],
        "staged_uploads": staged["handoff"]["staged_uploads"],
        "handoff": staged["handoff"],
        "draft": staged["draft"],
    }


# ================================================================== 2. 6-STAGE VIDEO PIPELINE

def _normalize_duration(duration_sec: int | float | None) -> int:
    try:
        d = int(round(float(duration_sec or 30)))
    except (TypeError, ValueError):
        d = 30
    d = max(5, min(120, d))
    # Snap to nearest multiple of 5 cleanly so 5s beat slicing is always exact
    rem = d % 5
    if rem:
        d = d + (5 - rem) if rem >= 3 else max(5, d - rem)
    return d


def _build_stage1_script(
    root: Path,
    ctx: dict,
    *,
    source_mode: str,
    title: str,
    prod: dict,
    av: dict,
    duration_sec: int,
    style: str,
    raw_script: str,
    idea_payload: dict | None,
) -> dict:
    pname = _short_phrase(prod.get("name") or "our product", 10)
    pain = _short_phrase((av.get("pain_points") or ["your daily routine taking longer than it should"])[0], 14)
    benefit = _short_phrase(prod.get("core_benefit") or (ctx.get("usps") or ["it just works cleanly every day"])[0], 14)
    features = _short_phrase(prod.get("key_features") or (ctx.get("usps") or ["thoughtful materials"])[0], 12)
    rebuttal = _short_phrase(((av.get("objections") or [{}])[0]).get("rebuttal") or "built with durable craft and backed by easy returns", 14)
    hist = _historical_video_signals(root)
    idea = idea_payload if isinstance(idea_payload, dict) else {}
    sc_idea = idea.get("bare_bones_script") if isinstance(idea.get("bare_bones_script"), dict) else {}

    if source_mode == "paste" and _clean_text(raw_script):
        spoken = _clean_text(raw_script)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", spoken) if s.strip()]
        n = len(sentences)
        hook_line = sentences[0] if n >= 1 else f"Wait, look at {pname}."
        setup_line = " ".join(sentences[1: max(2, n // 3)]) if n >= 2 else f"I kept running into {pain.lower()}."
        demo_line = " ".join(sentences[max(2, n // 3): max(3, (2 * n) // 3)]) if n >= 3 else f"Then I tested {pname} with {features}."
        turn_line = sentences[-2] if n >= 4 else "Honestly it is not magic, it is just consistently better."
        cta_line = sentences[-1] if n >= 2 else f"Worth checking out {pname} if you deal with that too."
        beats_outline = {
            "Hook": hook_line,
            "Setup": setup_line,
            "Demo": demo_line,
            "Turn": turn_line,
            "CTA": cta_line,
        }
    else:
        # scratch or from_idea
        idea_hook = _clean_text(sc_idea.get("hook_0_3s") or idea.get("one_line_hook") or "")
        idea_body = _clean_text(sc_idea.get("body_3_12s") or idea.get("angle") or "")
        idea_proof = _clean_text(sc_idea.get("proof_offer_12_20s") or "")
        idea_cta = _clean_text(sc_idea.get("cta_end") or "")

        if style == "animation_pixar":
            # Talking Object rule: first person POV, never use "you"
            hook_line = idea_hook or f"Another morning where everything on this counter gets ignored except the rush."
            setup_line = idea_body or f"Every day people settle for thin, cheap gear that leaves {pain.lower()}."
            demo_line = idea_proof or f"Then {pname} showed up with {features.lower()} and actually held steady."
            turn_line = "Nothing flashy. Just solid work from the inside out."
            cta_line = idea_cta or f"Some things are simply built to last longer."
        elif style == "cgi_doc":
            hook_line = idea_hook or f"Here is why {pain.lower()} keeps happening even when you spend more."
            setup_line = idea_body or f"It is not bad luck. It is a design flaw in standard alternatives."
            demo_line = idea_proof or f"{pname} changes the mechanism with {features.lower()}, so {benefit.lower()}."
            turn_line = f"Across daily trials, {rebuttal.lower()}, making the upgrade measurable by week 2."
            cta_line = idea_cta or f"Tap below to see how {pname} compares side by side."
        else:
            hook_line = idea_hook or f"Okay so I finally tested {pname} for 14 days after dealing with {pain.lower()}."
            setup_line = idea_body or f"Honestly I was skeptical because most options look fine on day 1 and fall short by week 2."
            demo_line = idea_proof or f"Right away you notice the {features.lower()}, and {benefit.lower()}."
            turn_line = f"It is not hype, just consistent every single morning. Even better, {rebuttal.lower()}."
            cta_line = idea_cta or f"If {pain.lower()} bugs you too, go check {pname} on the site."

        beats_outline = {
            "Hook": hook_line,
            "Setup": setup_line,
            "Demo": demo_line,
            "Turn": turn_line,
            "CTA": cta_line,
        }
        spoken = "\n\n".join(f"[{k}] {v}" for k, v in beats_outline.items())

    hook_variants = [
        {"tactic": "Direct Problem Callout", "awareness": "Problem Aware", "line": beats_outline["Hook"]},
        {"tactic": "Skeptic Turnaround", "awareness": "Solution Aware", "line": f"I almost skipped {pname} until I saw how it handled {pain.lower()}."},
        {"tactic": "Proof & Specifics", "awareness": "Product Aware", "line": (hist["top_hooks"][0] if hist["top_hooks"] else f"14 days with {pname}: here is what actually held up.")},
    ]

    # Strip any accidental banned words for the style
    preset = VIDEO_STYLE_PRESETS.get(style, VIDEO_STYLE_PRESETS["ugc"])
    for bw in preset.get("banned_words") or []:
        spoken = re.sub(rf"\b{re.escape(bw)}\b", "vivid" if bw == "cinematic" else "reliable", spoken, flags=re.I)

    return _clean_obj({
        "source_mode": source_mode,
        "title": _clean_text(title or idea.get("title") or f"{pname} - {preset['label']}"),
        "duration_sec": duration_sec,
        "spoken_script": spoken,
        "beat_outline": beats_outline,
        "hook_variants": hook_variants,
        "word_count": len(re.findall(r"\S+", spoken)),
        "target_words": round(duration_sec * 2.5),
        "historical_signals": hist,
        "idea_context": {
            "id": idea.get("id"),
            "landing_page": idea.get("suggested_landing_page"),
            "strategy_track": idea.get("strategy_track"),
            "stage": idea.get("stage"),
        } if idea else None,
    })


def _list_avatars_registry(root: Path) -> list[dict]:
    p = _desk_dir(root) / "avatars.json"
    data = _read_json(p, {"avatars": []})
    return list(data.get("avatars") or []) if isinstance(data, dict) else []


def _seed_selectable_avatars(root: Path, ctx: dict) -> list[dict]:
    custom = _list_avatars_registry(root)
    seeded: list[dict] = []
    for av in ctx.get("avatars") or []:
        demos = av.get("demographics") or {}
        seeded.append({
            "id": f"bb_{_safe_slug(av.get('name', 'avatar')).lower()}",
            "name": _clean_text(av.get("name") or "Brand Persona"),
            "source": "brand_brain",
            "role": _clean_text(av.get("role") or "Customer Persona"),
            "appearance": _clean_text(demos.get("Profile") or f"Natural everyday buyer matching {av.get('name')}"),
            "age_range": _clean_text(demos.get("Age") or "25 to 40"),
            "tone": _clean_text(av.get("tone") or "Warm, conversational"),
            "image_url": None,
            "image_path": None,
        })
    archetypes = [
        {
            "id": "arch_skeptic",
            "name": "Everyday Skeptic Creator",
            "source": "archetype",
            "role": "Relatable UGC Tester",
            "appearance": "Mid-30s everyday person in casual home knit/tee, natural hair, zero heavy makeup, warm window light",
            "age_range": "28 to 40",
            "tone": "Candid, grounded, conversational",
            "image_url": None,
            "image_path": None,
        },
        {
            "id": "arch_founder",
            "name": "Founder / Maker POV",
            "source": "archetype",
            "role": "Product Specialist",
            "appearance": "Confident studio founder in work apron or clean button-down inside bright workshop",
            "age_range": "30 to 45",
            "tone": "Clear, knowledgeable, direct",
            "image_url": None,
            "image_path": None,
        },
        {
            "id": "arch_podcast_duo",
            "name": "Two-Host Podcast Duo",
            "source": "archetype",
            "role": "Host + Guest Contrast Pair",
            "appearance": "Host camera-right (glasses, dark crewneck) and Guest camera-left (contrasting build/wardrobe, warm olive knit) at tabletop mics",
            "age_range": "28 to 42",
            "tone": "Unscripted banter, curious and specific",
            "image_url": None,
            "image_path": None,
        },
    ]
    return _clean_obj([*custom, *seeded, *archetypes])


def upload_avatar(root: Path, filename: str, raw_bytes: bytes, display_name: str = "") -> dict:
    """Save a custom creator/avatar reference image safely under outputs/creative_desk/avatars/."""
    root = Path(root)
    raw_fn = str(filename or "").strip()
    if not raw_fn or "\x00" in raw_fn or "/" in raw_fn or "\\" in raw_fn or ":" in raw_fn or ".." in raw_fn:
        raise ValueError("Invalid avatar filename (path traversal rejected)")
    if not raw_bytes:
        raise ValueError("Avatar image bytes are empty")
    if len(raw_bytes) > 20 * 1024 * 1024:
        raise ValueError("Avatar image must be under 20 MB")
    ext = Path(raw_fn).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError(f"Unsupported avatar image type '{ext}'. Use PNG, JPG, WEBP, or GIF.")

    av_dir = _avatars_dir(root)
    av_id = _new_id("av")
    stem = _safe_slug(Path(raw_fn).stem, "avatar")
    fname = f"{av_id}_{stem}{ext}"
    dest = av_dir / fname
    dest.write_bytes(raw_bytes)

    rel_path = f"avatars/{fname}"
    entry = _clean_obj({
        "id": av_id,
        "name": _clean_text(display_name or stem.replace("_", " ").title()),
        "source": "upload",
        "role": "Custom Creator Reference",
        "appearance": f"Exact person/reference from uploaded image {fname}",
        "filename": fname,
        "image_path": rel_path,
        "image_url": f"/api/desk/creative/media?path={urllib.parse.quote(rel_path)}",
        "created_at": _now_iso(),
    })
    reg_path = _desk_dir(root) / "avatars.json"
    reg = _read_json(reg_path, {"avatars": []})
    reg["avatars"] = [entry, *(reg.get("avatars") or [])][:50]
    _write_json(reg_path, reg)
    return entry


def _build_stage4_character_sheets(root: Path, ctx: dict, prod: dict, avatar_info: dict, style_id: str, script_data: dict) -> list[dict]:
    preset = VIDEO_STYLE_PRESETS.get(style_id, VIDEO_STYLE_PRESETS["ugc"])
    pname = _clean_text(prod.get("name") or "Hero Product")
    pdesc = _clean_text(prod.get("what_it_is") or pname)
    assets = _match_assets_for_product(root, pname)
    ref_img = assets[0]["url"] if assets else None
    spoken_low = str(script_data.get("spoken_script") or "").lower()

    sheets: list[dict] = []
    if style_id == "animation_pixar":
        sheets.append({
            "id": "char_lead_object",
            "name": f"Anthropomorphized {pname}",
            "role": "hero_character",
            "appearance": f"Pixar 3D stylized version of {pname} ({pdesc}) with expressive large eyes, arched eyebrows, expressive mouth, and tiny articulated gesture limbs.",
            "wardrobe": "Natural product surface, label/material preserved intact",
            "lighting": preset["lighting_rules"],
            "consistency_token": f"OBJ_HERO_{_safe_slug(pname).upper()[:14]}",
            "negative_prompt": preset["negative_prompt"],
            "image_prompt": _clean_text(f"Character turnaround sheet of {pname} as a Pixar 3D character with expressive face and arms, {preset['visual_bible']}, {preset['lighting_rules']}."),
            "reference_image_url": ref_img,
        })
    elif style_id == "podcast":
        sheets.extend([
            {
                "id": "char_guest",
                "name": f"Podcast Guest ({avatar_info.get('name', 'Specialist')})",
                "role": "co_host_left",
                "appearance": _clean_text(avatar_info.get("appearance") or "Late 30s guest, warm olive knit sweater, short textured hair, natural skin pores, relaxed posture, seated camera-left."),
                "wardrobe": "Warm olive textured knit crew, matte watch, zero logos",
                "lighting": preset["lighting_rules"],
                "consistency_token": "POD_GUEST_LEFT",
                "negative_prompt": preset["negative_prompt"],
                "image_prompt": _clean_text(f"Documentary portrait sheet of Podcast Guest seated camera-left at wooden desk with boom mic, {preset['visual_bible']}."),
                "reference_image_url": avatar_info.get("image_url"),
            },
            {
                "id": "char_host",
                "name": "Podcast Host",
                "role": "co_host_right",
                "appearance": "Early 40s host with wire-rim glasses, short beard, dark charcoal crewneck, distinctly different build and skin tone from guest, seated camera-right.",
                "wardrobe": "Fitted dark charcoal crewneck tee, casual headphones around neck",
                "lighting": preset["lighting_rules"],
                "consistency_token": "POD_HOST_RIGHT",
                "negative_prompt": preset["negative_prompt"],
                "image_prompt": _clean_text(f"Documentary portrait sheet of Podcast Host seated camera-right across from guest with boom mic, {preset['visual_bible']}."),
                "reference_image_url": None,
            },
        ])
    else:
        av_app = _clean_text(avatar_info.get("appearance") or f"Natural everyday creator representing {avatar_info.get('name', 'buyer')}, realistic skin texture and pores")
        sheets.append({
            "id": "char_lead",
            "name": _clean_text(avatar_info.get("name") or "Lead Creator"),
            "role": "lead_creator",
            "appearance": av_app,
            "wardrobe": "Casual everyday neutral cotton top, minimal jewelry, authentic lived-in home look",
            "lighting": preset["lighting_rules"],
            "consistency_token": f"CHAR_LEAD_{_safe_slug(avatar_info.get('name', 'LEAD')).upper()[:12]}",
            "negative_prompt": preset["negative_prompt"],
            "image_prompt": _clean_text(f"Multi-angle natural reference sheet of {av_app}, casual neutral wardrobe, {preset['visual_bible']}, {preset['lighting_rules']}."),
            "reference_image_url": avatar_info.get("image_url"),
        })

    if style_id != "animation_pixar":
        sheets.append({
            "id": "prop_hero_product",
            "name": pname,
            "role": "hero_product",
            "appearance": f"Exact physical {pname}: {pdesc}. Key features: {_clean_text(prod.get('key_features') or 'exact finish and silhouette')}.",
            "wardrobe": "Exact packaging/finish from brand_brain/assets/",
            "lighting": preset["lighting_rules"],
            "consistency_token": f"PROP_{_safe_slug(pname).upper()[:16]}",
            "negative_prompt": "warped label, wrong colorway, floating parts, melted geometry",
            "image_prompt": _clean_text(f"Orthographic front/side/in-hand reference sheet of {pname} ({pdesc}), {preset['visual_bible']}."),
            "reference_image_url": ref_img,
        })

    if "counter" in spoken_low or "kitchen" in spoken_low or "morning" in spoken_low or style_id == "comic_book":
        setting_desc = (
            "Artist workstation with copic markers, steel ruler, graphite pencils, and cream printed comic sheet"
            if style_id == "comic_book" else
            "Lived-in sunlit countertop surface with warm natural wood/stone grain and subtle everyday props"
        )
        sheets.append({
            "id": "prop_setting",
            "name": "Primary Environment / Prop Set",
            "role": "prop",
            "appearance": setting_desc,
            "wardrobe": "Consistent background layout across every 5s beat",
            "lighting": preset["lighting_rules"],
            "consistency_token": "SET_ENV_01",
            "negative_prompt": "cluttered random text, floating artifacts",
            "image_prompt": _clean_text(f"Clean establishing environment sheet: {setting_desc}, {preset['lighting_rules']}."),
            "reference_image_url": None,
        })

    return _clean_obj(sheets)


def _slice_5s_storyboard(duration_sec: int, script_data: dict, prod: dict, style_id: str, char_sheets: list[dict]) -> list[dict]:
    """Slice script into exact contiguous 5-second beats covering 0 to duration_sec."""
    d_sec = _normalize_duration(duration_sec)
    n_beats = max(1, d_sec // 5)
    outline = script_data.get("beat_outline") or {}
    pname = _clean_text(prod.get("name") or "product")
    preset = VIDEO_STYLE_PRESETS.get(style_id, VIDEO_STYLE_PRESETS["ugc"])
    lead_tok = char_sheets[0]["consistency_token"] if char_sheets else "CHAR_LEAD"
    prod_tok = next((c["consistency_token"] for c in char_sheets if c.get("role") == "hero_product"), lead_tok)

    # Map beat roles chronologically across n_beats
    ordered_lines: list[tuple[str, str]] = []
    for role in ("Hook", "Setup", "Demo", "Turn", "CTA"):
        txt = _clean_text(outline.get(role) or "")
        if txt:
            ordered_lines.append((role, txt))
    if not ordered_lines:
        ordered_lines = [("Hook", _clean_text(script_data.get("spoken_script") or f"Take a closer look at {pname}."))]

    # Split ordered_lines sentences/chunks evenly across n_beats
    beat_specs: list[dict] = []
    raw_chunks: list[tuple[str, str]] = []
    for role, txt in ordered_lines:
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", txt) if p.strip()]
        for p in parts or [txt]:
            raw_chunks.append((role, p))

    shot_types = ("Close-Up Selfie", "Medium Handheld", "Over-Shoulder / Hands-On", "Macro Detail", "Reaction Close-Up", "Wide Establishing")
    movements = (
        "Slight natural handheld sway, steady eye contact",
        "Gentle lean-in toward lens as point lands",
        "Natural tilt down from face to hands holding product",
        "Steady tight framing on material texture in action",
        "Subtle nod and slow pull-back to tabletop context",
        "Clean static hold with authentic micro-expressions",
    )

    for i in range(n_beats):
        start_s = i * 5
        end_s = (i + 1) * 5
        # Pick role & dialogue chunk proportionally
        if i == 0:
            role, vo = "Hook", ordered_lines[0][1]
        elif i == n_beats - 1:
            role, vo = "CTA", ordered_lines[-1][1]
        else:
            frac = i / max(1, n_beats - 1)
            c_idx = min(len(raw_chunks) - 1, max(0, int(round(frac * (len(raw_chunks) - 1)))))
            role, vo = raw_chunks[c_idx]

        if role == "Hook":
            action = f"{lead_tok} speaks directly to camera with raised-eyebrow curiosity; natural room background, no logo clutter."
            sfx = "Warm natural room tone, crisp breath intake"
            caption = " ".join(vo.split()[:6])
        elif role == "Setup":
            action = f"{lead_tok} gestures naturally while illustrating the everyday frustration before reaching for {prod_tok}."
            sfx = "Subtle ambient room tone, soft hand movement rustle"
            caption = " ".join(vo.split()[:6])
        elif role == "Demo":
            action = f"Close hands-on demonstration with {prod_tok}; {lead_tok} holds and uses {pname} clearly in frame under {preset['lighting_rules'].split(',')[0].lower()}."
            sfx = "Diegetic tactile product sound (pour/click/texture tap) + voice"
            caption = f"{pname}: real detail"
        elif role == "Turn":
            action = f"{lead_tok} gives an understated genuine nod of relief while setting {prod_tok} back on surface."
            sfx = "Soft surface set-down thud, natural vocal warmth"
            caption = "Consistent every morning"
        else:
            action = f"{lead_tok} holds {prod_tok} comfortably in foreground, relaxed smile and eye contact for soft closing beat."
            sfx = "Clean room tone fade, subtle soft click at end"
            caption = f"Explore {pname}"[:32]

        beat_specs.append({
            "beat_index": i,
            "beat_number": i + 1,
            "start_sec": start_s,
            "end_sec": end_s,
            "time_range": f"{start_s}-{end_s}s",
            "conversion_role": role,
            "shot_type": shot_types[i % len(shot_types)] if style_id != "claymation" else "Tabletop Diorama Macro",
            "camera_movement": movements[i % len(movements)],
            "subject_action": _clean_text(action),
            "dialogue_vo": _clean_text(vo),
            "on_screen_text": _clean_text(caption),
            "sfx": _clean_text(sfx),
            "render_status": "not_rendered",
            "rendered_clip_path": None,
            "rendered_clip_url": None,
            "render_provider": None,
            "job_id": None,
        })

    return _clean_obj(beat_specs)


def _compile_stage6_prompts(
    ctx: dict,
    prod: dict,
    style_id: str,
    char_sheets: list[dict],
    storyboard: list[dict],
) -> dict:
    preset = VIDEO_STYLE_PRESETS.get(style_id, VIDEO_STYLE_PRESETS["ugc"])
    pname = _clean_text(prod.get("name") or "Product")
    lead = char_sheets[0] if char_sheets else {"name": "Lead", "appearance": "Natural creator", "consistency_token": "CHAR_1"}
    prod_sheet = next((c for c in char_sheets if c.get("role") == "hero_product"), None)

    ref_legend = "@Image1 = " + _clean_text(lead.get("name")) + " (" + _clean_text(lead.get("appearance")) + ")"
    if prod_sheet:
        ref_legend += "\n@Image2 = " + _clean_text(prod_sheet.get("name")) + " (" + _clean_text(prod_sheet.get("appearance")) + ")"

    per_beat: list[dict] = []
    seedance_blocks: list[str] = []
    for b in storyboard:
        tr = b["time_range"]
        ts_bracket = f"[0:{b['start_sec']:02d}-0:{b['end_sec']:02d}]"
        seedance_p = _clean_text(
            f"9:16. 5 seconds. {preset['label']}.\n"
            f"{ref_legend}\n"
            f"Visual Lock: {preset['visual_bible']} {preset['lighting_rules']}\n"
            f"{ts_bracket} {b['shot_type']}. {b['camera_movement']}. {b['subject_action']} "
            f"On-screen text cue: \"{b['on_screen_text']}\".\n"
            f"Audio: {preset['audio_rules']} SFX: {b['sfx']}. Dialogue: \"{b['dialogue_vo']}\"\n"
            f"Avoid: {preset['negative_prompt']}"
        )
        higgsfield_p = _clean_text(
            f"Model: Higgsfield / Seedance 2.0 | Aspect: 9:16 | Duration: 5s | Beat {b['beat_number']} ({tr})\n"
            f"Subject & Props: {lead.get('consistency_token')} + {pname}\n"
            f"Motion & Camera: {b['camera_movement']} ({b['shot_type']})\n"
            f"Scene Action: {b['subject_action']} | Speech: \"{b['dialogue_vo']}\"\n"
            f"Style Lock: {preset['visual_bible']}\n"
            f"Negative Prompt: {preset['negative_prompt']}"
        )
        veo3_p = _clean_text(
            f"9:16 vertical 5-second video clip ({tr}). {preset['visual_bible']} "
            f"Camera: {b['camera_movement']}. Lighting: {preset['lighting_rules']}. "
            f"Action: {b['subject_action']} Spoken line in natural tone: \"{b['dialogue_vo']}\" "
            f"Ambient audio: {b['sfx']}. Exclude: {preset['negative_prompt']}."
        )
        kling_p = _clean_text(
            f"[Kling 9:16 | 5s | {tr}] {b['shot_type']}, {b['camera_movement']}. "
            f"{b['subject_action']} Keep {lead.get('consistency_token')} and {pname} consistent. "
            f"Style: {preset['visual_bible']} | Negative: {preset['negative_prompt']}"
        )

        # Enforce banned words per style (notably never "cinematic" in ugc)
        for bw in preset.get("banned_words") or []:
            rep = "vivid" if bw == "cinematic" else "reliable"
            seedance_p = re.sub(rf"\b{re.escape(bw)}\b", rep, seedance_p, flags=re.I)
            higgsfield_p = re.sub(rf"\b{re.escape(bw)}\b", rep, higgsfield_p, flags=re.I)
            veo3_p = re.sub(rf"\b{re.escape(bw)}\b", rep, veo3_p, flags=re.I)
            kling_p = re.sub(rf"\b{re.escape(bw)}\b", rep, kling_p, flags=re.I)

        per_beat.append({
            "beat_index": b["beat_index"],
            "time_range": tr,
            "conversion_role": b["conversion_role"],
            "seedance": seedance_p,
            "higgsfield": higgsfield_p,
            "veo3": veo3_p,
            "kling": kling_p,
        })
        seedance_blocks.append(f"--- Beat {b['beat_number']} ({tr} | {b['conversion_role']}) ---\n{seedance_p}")

    return _clean_obj({
        "aspect_ratio": preset["aspect_ratio"],
        "style_id": style_id,
        "full_seedance_package": "\n\n".join(seedance_blocks),
        "per_beat": per_beat,
    })


def _video_project_path(root: Path, project_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,80}", str(project_id or "")):
        raise ValueError("Invalid video project ID")
    return _video_dir(root) / f"{project_id}.json"


def _load_video_project(root: Path, project_id: str) -> dict:
    p = _video_project_path(root, project_id)
    if not p.is_file():
        raise ValueError(f"Video project '{project_id}' not found")
    return json.loads(p.read_text(encoding="utf-8"))


def _save_video_project(root: Path, proj: dict) -> dict:
    proj["updated_at"] = _now_iso()
    p = _video_project_path(root, proj["id"])
    _write_json(p, proj)
    return proj


def list_video_projects(root: Path) -> list[dict]:
    vdir = _video_dir(root)
    out: list[dict] = []
    for p in sorted(vdir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({
                "id": d.get("id"),
                "title": d.get("title"),
                "product": d.get("product"),
                "style": d.get("style"),
                "duration_sec": d.get("duration_sec"),
                "current_stage": d.get("current_stage", 1),
                "source_mode": d.get("source_mode"),
                "updated_at": d.get("updated_at"),
                "sent_to_launch": bool(d.get("sent_to_launch")),
            })
        except (OSError, ValueError):
            continue
    return out


def get_video_state(root: Path, project_id: str | None = None) -> dict:
    root = Path(root)
    ctx = brand_brain.compile_context(root, "video")
    projects = list_video_projects(root)
    active = None
    if project_id:
        active = _load_video_project(root, project_id)
    elif projects:
        try:
            active = _load_video_project(root, projects[0]["id"])
        except ValueError:
            active = None
    env = env_util.load_env(root)
    return {
        "brand_name": ctx["brand_name"],
        "brain_hash": ctx["brain_hash"],
        "products": ctx["products"].get("catalog") or [],
        "hero_product": ctx["hero_product"],
        "avatars_registry": _seed_selectable_avatars(root, ctx),
        "style_presets": list(VIDEO_STYLE_PRESETS.values()),
        "projects": projects,
        "active_project": active,
        "providers": {
            "seedance": bool(env.get("SEEDANCE_API_KEY")),
            "higgsfield": bool(env.get("HIGGSFIELD_API_KEY")),
            "veo3": bool(env.get("VEO_API_KEY") or env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")),
            "kling": bool(env.get("KLING_API_KEY")),
        },
    }


def create_video_project(
    root: Path,
    source_mode: str = "scratch",
    title: str = "",
    product: str = "",
    avatar_name: str = "",
    duration_sec: int = 30,
    style: str = "ugc",
    raw_script: str = "",
    idea_payload: dict | None = None,
) -> dict:
    """Create a 6-stage video project initialized with Brand Brain context and all stages primed."""
    root = Path(root)
    sm = str(source_mode or "scratch").strip().lower()
    if sm not in ("scratch", "paste", "from_idea"):
        raise ValueError("source_mode must be 'scratch', 'paste', or 'from_idea'")

    style_id = str(style or "ugc").strip().lower()
    if style_id not in VIDEO_STYLE_PRESETS:
        style_id = "ugc"

    d_sec = _normalize_duration(duration_sec)
    ctx = brand_brain.compile_context(root, "video")
    idea = idea_payload if isinstance(idea_payload, dict) else {}

    eff_prod_name = product or idea.get("category_or_product") or idea.get("product")
    eff_av_name = avatar_name or ((idea.get("avatar") or {}).get("name") if isinstance(idea.get("avatar"), dict) else idea.get("avatar"))

    prod = _pick_product(ctx, eff_prod_name)
    av_raw = _pick_avatar(ctx, eff_av_name)
    avatars_reg = _seed_selectable_avatars(root, ctx)
    av_selected = next(
        (a for a in avatars_reg if a["name"].lower() == av_raw["name"].lower()),
        avatars_reg[0] if avatars_reg else {"id": "default", "name": av_raw["name"], "appearance": "Everyday customer"},
    )

    stage1 = _build_stage1_script(
        root, ctx,
        source_mode=sm,
        title=title,
        prod=prod,
        av=av_raw,
        duration_sec=d_sec,
        style=style_id,
        raw_script=raw_script,
        idea_payload=idea,
    )
    stage2 = {
        "selected_avatar_id": av_selected["id"],
        "selected_avatar": av_selected,
        "available_avatars": avatars_reg,
    }
    stage3 = {
        "selected_style": style_id,
        "preset": VIDEO_STYLE_PRESETS[style_id],
    }
    stage4 = _build_stage4_character_sheets(root, ctx, prod, av_selected, style_id, stage1)
    stage5 = _slice_5s_storyboard(d_sec, stage1, prod, style_id, stage4)
    stage6 = _compile_stage6_prompts(ctx, prod, style_id, stage4, stage5)

    proj_id = _new_id("vid")
    project = _clean_obj({
        "id": proj_id,
        "title": stage1["title"],
        "source_mode": sm,
        "product": prod["name"],
        "duration_sec": d_sec,
        "style": style_id,
        "brain_hash": ctx["brain_hash"],
        "current_stage": 1,
        "completed_stages": [1],
        "stages": {
            "script": stage1,
            "avatar": stage2,
            "style": stage3,
            "character_sheets": stage4,
            "storyboard": stage5,
            "prompts_and_render": stage6,
        },
        "renders": [],
        "sent_to_launch": False,
        "launch_handoff_id": None,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    })
    return _save_video_project(root, project)


_STAGE_NAMES: dict[str, tuple[int, str]] = {
    "1": (1, "script"),
    "script": (1, "script"),
    "2": (2, "avatar"),
    "avatar": (2, "avatar"),
    "3": (3, "style"),
    "style": (3, "style"),
    "4": (4, "character_sheets"),
    "character_sheets": (4, "character_sheets"),
    "5": (5, "storyboard"),
    "storyboard": (5, "storyboard"),
    "6": (6, "prompts_and_render"),
    "prompts_and_render": (6, "prompts_and_render"),
}


def advance_video_stage(root: Path, project_id: str, stage: str | int, payload: dict | None = None, use_ai: bool = False) -> dict:
    """Update or regenerate any stage 1-6 cleanly and cascade derived artifacts."""
    root = Path(root)
    proj = _load_video_project(root, project_id)
    key = str(stage or "").strip().lower()
    if key not in _STAGE_NAMES:
        raise ValueError(f"Unknown video stage '{stage}'. Must be 1-6 or script/avatar/style/character_sheets/storyboard/prompts_and_render.")
    stage_num, stage_name = _STAGE_NAMES[key]
    data = payload if isinstance(payload, dict) else {}

    ctx = brand_brain.compile_context(root, "video")
    prod = _pick_product(ctx, data.get("product") or proj.get("product"))
    stages = proj["stages"]

    if stage_name == "script":
        s1 = dict(stages.get("script") or {})
        if data.get("regenerate"):
            d_sec = _normalize_duration(data.get("duration_sec") or proj.get("duration_sec"))
            av = _pick_avatar(ctx, (stages.get("avatar") or {}).get("selected_avatar", {}).get("name"))
            s1 = _build_stage1_script(
                root, ctx,
                source_mode="scratch",
                title=data.get("title") or proj.get("title") or "",
                prod=prod,
                av=av,
                duration_sec=d_sec,
                style=proj.get("style", "ugc"),
                raw_script="",
                idea_payload=None,
            )
        else:
            if data.get("title"):
                s1["title"] = _clean_text(data["title"])
                proj["title"] = s1["title"]
            if data.get("duration_sec"):
                d_sec = _normalize_duration(data["duration_sec"])
                s1["duration_sec"] = d_sec
                proj["duration_sec"] = d_sec
            if "spoken_script" in data:
                s1["spoken_script"] = _clean_text(data["spoken_script"])
                s1["word_count"] = len(re.findall(r"\S+", s1["spoken_script"]))
            if isinstance(data.get("beat_outline"), dict):
                s1["beat_outline"] = _clean_obj(data["beat_outline"])
            elif "spoken_script" in data:
                # Re-sync beat outline from spoken script if no explicit outline given
                lines = [ln.strip() for ln in s1["spoken_script"].splitlines() if ln.strip()]
                if lines:
                    s1["beat_outline"] = {
                        "Hook": lines[0],
                        "Setup": lines[1] if len(lines) > 1 else lines[0],
                        "Demo": lines[2] if len(lines) > 2 else lines[-1],
                        "Turn": lines[3] if len(lines) > 3 else lines[-1],
                        "CTA": lines[-1],
                    }
        stages["script"] = s1
        stages["character_sheets"] = _build_stage4_character_sheets(
            root, ctx, prod, (stages.get("avatar") or {}).get("selected_avatar") or {}, proj["style"], s1
        )
        stages["storyboard"] = _slice_5s_storyboard(proj["duration_sec"], s1, prod, proj["style"], stages["character_sheets"])
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"])

    elif stage_name == "avatar":
        av_reg = _seed_selectable_avatars(root, ctx)
        av_id = data.get("avatar_id") or data.get("selected_avatar_id")
        av_obj = data.get("avatar") if isinstance(data.get("avatar"), dict) else None
        if not av_obj and av_id:
            av_obj = next((a for a in av_reg if a["id"] == av_id or a["name"].lower() == str(av_id).lower()), None)
        if not av_obj and data.get("avatar_name"):
            av_obj = next((a for a in av_reg if a["name"].lower() == str(data["avatar_name"]).lower()), None)
        if not av_obj:
            av_obj = (stages.get("avatar") or {}).get("selected_avatar") or (av_reg[0] if av_reg else {})
        stages["avatar"] = {
            "selected_avatar_id": av_obj.get("id"),
            "selected_avatar": av_obj,
            "available_avatars": av_reg,
        }
        stages["character_sheets"] = _build_stage4_character_sheets(
            root, ctx, prod, av_obj, proj["style"], stages["script"]
        )
        stages["storyboard"] = _slice_5s_storyboard(proj["duration_sec"], stages["script"], prod, proj["style"], stages["character_sheets"])
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"])

    elif stage_name == "style":
        st_id = str(data.get("style") or data.get("selected_style") or proj.get("style") or "ugc").strip().lower()
        if st_id not in VIDEO_STYLE_PRESETS:
            raise ValueError(f"Unknown video style '{st_id}'")
        proj["style"] = st_id
        stages["style"] = {"selected_style": st_id, "preset": VIDEO_STYLE_PRESETS[st_id]}
        av_obj = (stages.get("avatar") or {}).get("selected_avatar") or {}
        stages["character_sheets"] = _build_stage4_character_sheets(root, ctx, prod, av_obj, st_id, stages["script"])
        stages["storyboard"] = _slice_5s_storyboard(proj["duration_sec"], stages["script"], prod, st_id, stages["character_sheets"])
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, st_id, stages["character_sheets"], stages["storyboard"])

    elif stage_name == "character_sheets":
        if isinstance(data.get("character_sheets"), list) and not data.get("regenerate"):
            stages["character_sheets"] = _clean_obj(data["character_sheets"])
        else:
            av_obj = (stages.get("avatar") or {}).get("selected_avatar") or {}
            stages["character_sheets"] = _build_stage4_character_sheets(root, ctx, prod, av_obj, proj["style"], stages["script"])
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"])

    elif stage_name == "storyboard":
        if isinstance(data.get("storyboard"), list) and not data.get("regenerate"):
            beats = []
            for idx, raw_b in enumerate(data["storyboard"]):
                start_s = idx * 5
                end_s = (idx + 1) * 5
                b = dict(raw_b)
                b["beat_index"] = idx
                b["beat_number"] = idx + 1
                b["start_sec"] = start_s
                b["end_sec"] = end_s
                b["time_range"] = f"{start_s}-{end_s}s"
                beats.append(_clean_obj(b))
            if beats:
                proj["duration_sec"] = len(beats) * 5
                stages["storyboard"] = beats
        else:
            d_sec = _normalize_duration(data.get("duration_sec") or proj.get("duration_sec"))
            proj["duration_sec"] = d_sec
            stages["storyboard"] = _slice_5s_storyboard(d_sec, stages["script"], prod, proj["style"], stages["character_sheets"])
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"])

    elif stage_name == "prompts_and_render":
        if data.get("regenerate") or not stages.get("prompts_and_render"):
            stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"])
        elif isinstance(data.get("per_beat"), list):
            p6 = dict(stages.get("prompts_and_render") or {})
            p6["per_beat"] = _clean_obj(data["per_beat"])
            stages["prompts_and_render"] = p6

    proj["current_stage"] = max(int(proj.get("current_stage") or 1), stage_num)
    completed = sorted(set([*(proj.get("completed_stages") or []), *range(1, stage_num + 1)]))
    proj["completed_stages"] = completed
    return _save_video_project(root, proj)


def render_video_clip(
    root: Path,
    project_id: str,
    beat_index: int | None = None,
    provider: str = "seedance",
    fetcher=None,
) -> dict:
    """Render a 5s storyboard beat via Seedance 2.0 / Higgsfield / Veo 3 / Kling (supports mocked fetcher)."""
    root = Path(root)
    proj = _load_video_project(root, project_id)
    storyboard = (proj.get("stages") or {}).get("storyboard") or []
    prompts_pkg = ((proj.get("stages") or {}).get("prompts_and_render") or {}).get("per_beat") or []

    idx = 0 if beat_index is None else int(beat_index)
    if idx < 0 or idx >= len(storyboard):
        raise ValueError(f"beat_index {idx} out of range (0..{max(0, len(storyboard) - 1)})")

    beat = storyboard[idx]
    prompt_entry = next((p for p in prompts_pkg if int(p.get("beat_index", -1)) == idx), None) or (prompts_pkg[idx] if idx < len(prompts_pkg) else {})
    prov = str(provider or "seedance").strip().lower()
    if prov not in ("seedance", "higgsfield", "veo3", "veo", "kling"):
        raise ValueError(f"Unsupported video provider '{provider}'")
    if prov == "veo":
        prov = "veo3"

    prompt_text = _clean_text(prompt_entry.get(prov) or prompt_entry.get("seedance") or beat.get("subject_action") or "")
    env = env_util.load_env(root)

    if prov == "seedance":
        key = (env.get("SEEDANCE_API_KEY") or "").strip()
        key_name = "SEEDANCE_API_KEY"
        base_url = (env.get("SEEDANCE_BASE_URL") or "https://api.seedance.ai/v1").rstrip("/")
        model = (env.get("SEEDANCE_MODEL") or "seedance-2.0").strip()
        url = f"{base_url}/videos/generations"
        payload = {"model": model, "prompt": prompt_text, "aspect_ratio": "9:16", "duration": 5, "audio": True}
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
    elif prov == "higgsfield":
        key = (env.get("HIGGSFIELD_API_KEY") or "").strip()
        key_name = "HIGGSFIELD_API_KEY"
        url = "https://platform.higgsfield.ai/v1/generations"
        payload = {"model": "seedance-2.0", "prompt": prompt_text, "aspect_ratio": "9:16", "duration": 5}
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
        if env.get("HIGGSFIELD_API_SECRET"):
            headers["hf-secret"] = env["HIGGSFIELD_API_SECRET"]
    elif prov == "veo3":
        key = (env.get("VEO_API_KEY") or env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") or "").strip()
        key_name = "VEO_API_KEY"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/veo-3.0-generate-preview:predictLongRunning?key={urllib.parse.quote(key)}"
        payload = {"instances": [{"prompt": prompt_text}], "parameters": {"aspectRatio": "9:16", "durationSeconds": 5}}
        headers = {"Content-Type": "application/json"}
    else:
        key = (env.get("KLING_API_KEY") or "").strip()
        key_name = "KLING_API_KEY"
        url = "https://api.klingai.com/v1/videos/text2video"
        payload = {"model": "kling-v2", "prompt": prompt_text, "aspect_ratio": "9:16", "duration": "5"}
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}

    if not key:
        return {
            "ok": False,
            "status": "missing_api_key",
            "provider": prov,
            "beat_index": idx,
            "error": f"{key_name} is not configured in .env. Copy the formatted prompt for manual generation.",
            "prompt": prompt_text,
            "project": proj,
        }

    status, raw, ctype = _call_fetcher(fetcher, url, payload=payload, headers=headers, method="POST")
    if status < 200 or status >= 300:
        err_msg = _clean_text(raw.decode("utf-8", errors="replace")[:260] or f"HTTP {status}")
        beat["render_status"] = "error"
        beat["render_error"] = err_msg
        _save_video_project(root, proj)
        return {
            "ok": False,
            "status": "error",
            "provider": prov,
            "beat_index": idx,
            "error": err_msg,
            "prompt": prompt_text,
            "project": proj,
        }

    # Parse response: direct MP4 bytes, base64 video, remote URL, or async task_id
    clip_bytes = None
    remote_url = None
    job_id = None
    if "video/" in ctype or raw[:8].endswith(b"ftyp"):
        clip_bytes = raw
    else:
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict):
            b64 = parsed.get("video_base64") or parsed.get("b64_json") or ((parsed.get("data") or [{}])[0].get("b64_json") if isinstance(parsed.get("data"), list) and parsed.get("data") else None)
            if b64:
                clip_bytes = base64.b64decode(b64)
            remote_url = parsed.get("video_url") or parsed.get("url") or parsed.get("output_url") or ((parsed.get("data") or [{}])[0].get("url") if isinstance(parsed.get("data"), list) and parsed.get("data") else None)
            job_id = parsed.get("task_id") or parsed.get("job_id") or parsed.get("id") or parsed.get("name")

    rel_path = None
    clip_url = remote_url
    if clip_bytes:
        fname = f"{_safe_slug(project_id, 'vid')}_beat{idx}.mp4"
        (_media_dir(root) / fname).write_bytes(clip_bytes)
        rel_path = f"media/{fname}"
        clip_url = f"/api/desk/creative/media?path={urllib.parse.quote(rel_path)}"
        render_status = "rendered"
    elif remote_url:
        render_status = "rendered"
    elif job_id:
        render_status = "queued"
    else:
        render_status = "error"

    beat["render_status"] = render_status
    beat["render_provider"] = prov
    beat["rendered_clip_path"] = rel_path
    beat["rendered_clip_url"] = clip_url
    beat["job_id"] = job_id
    beat["render_error"] = None if render_status != "error" else "No clip URL or job ID in provider response"

    proj.setdefault("renders", []).insert(0, {
        "beat_index": idx,
        "provider": prov,
        "status": render_status,
        "clip_path": rel_path,
        "clip_url": clip_url,
        "job_id": job_id,
        "at": _now_iso(),
    })
    proj["current_stage"] = 6
    proj["completed_stages"] = sorted(set([*(proj.get("completed_stages") or []), 1, 2, 3, 4, 5, 6]))
    _save_video_project(root, proj)

    return {
        "ok": render_status in ("rendered", "queued"),
        "status": render_status,
        "provider": prov,
        "beat_index": idx,
        "clip_path": rel_path,
        "clip_url": clip_url,
        "job_id": job_id,
        "prompt": prompt_text,
        "project": proj,
    }


def send_video_to_launch(root: Path, project_id: str) -> dict:
    """Stage video script, Stage 6 prompts, and rendered clips into Launch handoff + log Brand Brain change."""
    root = Path(root)
    proj = _load_video_project(root, project_id)
    s1 = (proj.get("stages") or {}).get("script") or {}
    s5 = (proj.get("stages") or {}).get("storyboard") or []
    s6 = (proj.get("stages") or {}).get("prompts_and_render") or {}

    media_paths: list[Path] = []
    for b in s5:
        rel = b.get("rendered_clip_path")
        if rel:
            try:
                media_paths.append(resolve_safe_media_path(root, rel))
            except ValueError:
                pass

    hooks = [h.get("line") for h in (s1.get("hook_variants") or []) if h.get("line")]
    spoken = _clean_text(s1.get("spoken_script") or "")
    primary_texts = [spoken[:750]] if spoken else [f"Watch {proj.get('title', 'new video ad')}"]
    headlines = [str(h)[:40] for h in hooks[:5]] or [str(proj.get("title") or "Video Ad")[:40]]

    staged = _stage_launch_bundle(
        root,
        kind="video",
        title=proj.get("title") or f"Video Ad - {proj.get('product')}",
        product=proj.get("product") or "",
        primary_texts=primary_texts,
        headlines=headlines,
        media_paths=media_paths,
        brief_notes=s6.get("full_seedance_package") or spoken,
        source_ids=[proj["id"]],
        extra={
            "duration_sec": proj.get("duration_sec"),
            "style": proj.get("style"),
            "prompts": s6.get("per_beat") or [],
        },
    )

    proj["sent_to_launch"] = True
    proj["launch_handoff_id"] = staged["handoff"]["id"]
    _save_video_project(root, proj)

    brand_brain.log_recent_change(
        root,
        "Creative Handoff",
        f"Sent video project '{proj['title']}' ({proj['duration_sec']}s {proj['style']}) to Launch Studio (draft {staged['draft']['id']})",
    )

    return {
        "ok": True,
        "handoff_id": staged["handoff"]["id"],
        "draft_id": staged["draft"]["id"],
        "staged_uploads": staged["handoff"]["staged_uploads"],
        "handoff": staged["handoff"],
        "draft": staged["draft"],
    }


# ================================================================== 3. INFLUENCERS & CREATOR MARKETING

def _load_influencers_state(root: Path) -> dict:
    p = _desk_dir(root) / "influencers.json"
    data = _read_json(p, {"creators": [], "analyses": [], "deals": [], "contracts": [], "updated_at": None})
    if not isinstance(data, dict):
        data = {"creators": [], "analyses": [], "deals": [], "contracts": [], "updated_at": None}
    for k in ("creators", "analyses", "deals", "contracts"):
        data.setdefault(k, [])
    return data


def _save_influencers_state(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "influencers.json", data)
    return data


def get_influencers_state(root: Path) -> dict:
    root = Path(root)
    ctx = brand_brain.compile_context(root, "general")
    st = _load_influencers_state(root)
    env = env_util.load_env(root)
    return {
        "brand_name": ctx["brand_name"],
        "brain_hash": ctx["brain_hash"],
        "products": ctx["products"].get("catalog") or [],
        "hero_product": ctx["hero_product"],
        "creators": st.get("creators") or [],
        "analyses": st.get("analyses") or [],
        "deals": st.get("deals") or [],
        "contracts": st.get("contracts") or [],
        "deal_statuses": list(DEAL_STATUSES),
        "updated_at": st.get("updated_at"),
        "providers": {
            "apify": bool(env.get("APIFY_API_KEY")),
            "firecrawl": bool(env.get("FIRECRAWL_API_KEY")),
        },
    }


def _estimate_fee_range(followers: int, currency: str = "INR") -> tuple[int, str]:
    f = max(1000, int(followers or 10000))
    if currency == "INR":
        mid = int(round(max(3000, min(150000, f * 0.25)) / 500) * 500)
        lo, hi = int(round(mid * 0.75 / 500) * 500), int(round(mid * 1.3 / 500) * 500)
        return mid, f"Rs {lo:,} to Rs {hi:,}"
    mid = int(round(max(150, min(5000, f * 0.015)) / 25) * 25)
    lo, hi = int(round(mid * 0.75 / 25) * 25), int(round(mid * 1.3 / 25) * 25)
    return mid, f"${lo:,} to ${hi:,}"


def _score_creator_fit(creator: dict, ctx: dict, niche: str, min_f: int, max_f: int) -> tuple[int, str]:
    text = f"{creator.get('niche', '')} {creator.get('bio', '')} {creator.get('handle', '')}".lower()
    brand_terms = set(re.findall(r"[a-z0-9]{4,}", f"{ctx.get('summary', '')} {niche} {ctx.get('hero_product', '')}".lower()))
    overlap = [t for t in brand_terms if t in text]
    fol = int(creator.get("followers") or 0)
    in_band = min_f <= fol <= max_f
    eng = float(creator.get("engagement_rate") or 3.2)

    score = 52 + min(24, len(overlap) * 6) + (12 if in_band else 0) + min(12, int(eng * 2.2))
    score = max(35, min(98, score))
    av_name = (ctx.get("avatars") or [{}])[0].get("name") or "core buyers"
    rationale = (
        f"Matches {av_name} interests ({', '.join(overlap[:3]) or niche or 'category craft'}) "
        f"with {eng:.1f}% engagement at {fol:,} followers."
    )
    return score, _clean_text(rationale)


def discover_creators(
    root: Path,
    niche: str = "",
    platform: str = "instagram",
    min_followers: int = 5000,
    max_followers: int = 250000,
    limit: int = 10,
    fetcher=None,
) -> dict:
    """Discover & rank creators aligned to Brand Brain ICP using Apify/Firecrawl (or structured offline discovery)."""
    root = Path(root)
    ctx = brand_brain.compile_context(root, "general")
    gl = brand_brain.parse_brand_guidelines(root)
    category = _clean_text(gl.get("category") or "consumer lifestyle")
    eff_niche = _clean_text(niche or category)
    plat = str(platform or "instagram").strip().lower()
    min_f = max(500, int(min_followers or 5000))
    max_f = max(min_f, int(max_followers or 250000))
    lim = max(1, min(30, int(limit or 10)))

    bb_json = {}
    if (root / "brand_brain.json").is_file():
        bb_json = _read_json(root / "brand_brain.json", {})
    currency = str((bb_json.get("identity") or {}).get("currency") or "INR")

    env = env_util.load_env(root)
    apify_key = (env.get("APIFY_API_KEY") or "").strip()
    fc_key = (env.get("FIRECRAWL_API_KEY") or "").strip()

    raw_profiles: list[dict] = []
    source = "brand_brain_discovery"

    if apify_key:
        url = f"https://api.apify.com/v2/acts/apify~instagram-profile-scraper/run-sync-get-dataset-items?token={urllib.parse.quote(apify_key)}"
        st, raw, _ = _call_fetcher(
            fetcher, url,
            payload={"search": eff_niche, "resultsLimit": lim, "platform": plat},
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if 200 <= st < 300:
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                items = parsed if isinstance(parsed, list) else (parsed.get("items") or parsed.get("data") or [])
                for it in items:
                    if isinstance(it, dict) and (it.get("handle") or it.get("username") or it.get("name")):
                        raw_profiles.append(it)
                if raw_profiles:
                    source = "apify"
            except ValueError:
                pass
    elif fc_key:
        url = "https://api.firecrawl.dev/v1/search"
        st, raw, _ = _call_fetcher(
            fetcher, url,
            payload={"query": f"{plat} creator {eff_niche} review", "limit": lim},
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {fc_key}"},
            method="POST",
        )
        if 200 <= st < 300:
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                for it in (parsed.get("data") or []):
                    if isinstance(it, dict):
                        raw_profiles.append(it)
                if raw_profiles:
                    source = "firecrawl"
            except ValueError:
                pass

    if not raw_profiles:
        # Structured ICP-grounded creator candidates within requested follower band
        niche_slug = _safe_slug(eff_niche.split()[0] if eff_niche else "studio", "daily").lower()
        templates = [
            (f"@{niche_slug}.rituals", "Everyday Ritual Creator", 0.18, 4.6, "Morning routines, honest tactile gear reviews"),
            (f"@homewith_{niche_slug}", "Home & Design Curator", 0.32, 3.9, "Apartment setups, functional home upgrades"),
            (f"@{niche_slug}_tested", "Side-by-Side Reviewer", 0.24, 4.2, "Detail-focused comparison reels and durability tests"),
            (f"@slowmorning_{niche_slug}", "Mindful Lifestyle Host", 0.45, 3.7, "Calm storytelling, gift guides, unboxing"),
            (f"@crafted_{niche_slug}", "Craft & Material Nerd", 0.14, 5.1, "Deep dives on build quality, materials, longevity"),
            (f"@realpick_{niche_slug}", "No-Hype Buyer Guide", 0.55, 3.5, "Practical everyday value checks and honest turns"),
            (f"@daily_{niche_slug}_lab", "Routine Optimizer", 0.28, 4.4, "Habit experiments and 14-day product logs"),
            (f"@gifting_{niche_slug}", "Occasion & Gifting Edit", 0.62, 3.8, "Housewarming picks, packaging & unboxing clips"),
            (f"@clean_{niche_slug}_studio", "Minimalist Aesthetician", 0.20, 4.8, "Neutral visual compositions and calm voiceovers"),
            (f"@ask_{niche_slug}", "Community Q&A Creator", 0.38, 4.1, "Answering buyer questions with real demos"),
        ]
        span = max(1000, max_f - min_f)
        for idx in range(lim):
            h_tpl, name_tpl, frac, eng, bio_tpl = templates[idx % len(templates)]
            handle = h_tpl if idx < len(templates) else f"{h_tpl}{idx + 1}"
            fol = int(min_f + span * ((frac + (idx * 0.07)) % 0.92))
            raw_profiles.append({
                "handle": handle,
                "name": name_tpl,
                "platform": plat,
                "followers": fol,
                "engagement_rate": eng,
                "niche": eff_niche,
                "bio": f"{bio_tpl} | {eff_niche}",
                "profile_url": f"https://{plat}.com/{handle.lstrip('@')}",
            })

    hero = ctx.get("hero_product") or "hero SKU"
    av_first = (ctx.get("avatars") or [{}])[0].get("name") or "Core Buyer"
    ranked: list[dict] = []
    for prof in raw_profiles[:lim]:
        handle = str(prof.get("handle") or prof.get("username") or "").strip()
        if handle and not handle.startswith("@"):
            handle = "@" + handle
        if not handle:
            handle = f"@creator_{len(ranked) + 1}"
        fol = int(prof.get("followers") or prof.get("followersCount") or max(min_f, 15000))
        eng = float(prof.get("engagement_rate") or prof.get("engagementRate") or 3.8)
        fit_score, rationale = _score_creator_fit(
            {"niche": prof.get("niche") or eff_niche, "bio": prof.get("bio") or prof.get("biography") or "", "handle": handle, "followers": fol, "engagement_rate": eng},
            ctx, eff_niche, min_f, max_f,
        )
        mid_fee, fee_lbl = _estimate_fee_range(fol, currency=currency)
        ranked.append(_clean_obj({
            "id": _new_id("cr"),
            "handle": handle,
            "name": _clean_text(prof.get("name") or prof.get("fullName") or handle.lstrip("@").replace("_", " ").title()),
            "platform": str(prof.get("platform") or plat),
            "profile_url": str(prof.get("profile_url") or prof.get("url") or f"https://{plat}.com/{handle.lstrip('@')}"),
            "followers": fol,
            "engagement_rate": round(eng, 2),
            "niche": _clean_text(prof.get("niche") or eff_niche),
            "bio": _clean_text(prof.get("bio") or prof.get("biography") or eff_niche),
            "fit_score": fit_score,
            "audience_overlap_rationale": rationale,
            "estimated_fee_mid": mid_fee,
            "estimated_fee_range": fee_lbl,
            "suggested_pitch_angle": _clean_text(f"Seed {hero} for an unscripted 14-day routine check targeting {av_first}."),
            "source": source,
            "discovered_at": _now_iso(),
        }))

    ranked.sort(key=lambda x: x["fit_score"], reverse=True)
    st = _load_influencers_state(root)
    st["creators"] = ranked
    _save_influencers_state(root, st)

    return {
        "ok": True,
        "source": source,
        "niche": eff_niche,
        "platform": plat,
        "creators": ranked,
    }


def _normalize_handle_and_url(handle_or_url: str, platform: str = "instagram") -> tuple[str, str]:
    raw = str(handle_or_url or "").strip()
    if not raw:
        raise ValueError("Creator handle or profile URL is required")
    if re.match(r"^https?://", raw, re.I):
        parsed = urllib.parse.urlsplit(raw)
        path_part = parsed.path.strip("/").split("/")[0] or "creator"
        handle = "@" + path_part.lstrip("@")
        return handle, raw
    handle = "@" + raw.lstrip("@")
    return handle, f"https://{platform}.com/{handle.lstrip('@')}"


def analyze_creator_and_script(
    root: Path,
    handle_or_url: str,
    platform: str = "instagram",
    sample_notes: str = "",
    product_override: str = "",
    fetcher=None,
) -> dict:
    """Analyze a creator's style, match the best SKU from products-and-positioning.md, and generate a custom script."""
    root = Path(root)
    plat = str(platform or "instagram").strip().lower()
    handle, profile_url = _normalize_handle_and_url(handle_or_url, plat)
    ctx = brand_brain.compile_context(root, "general")
    prod_data = brand_brain.parse_products(root)
    catalog = prod_data.get("catalog") or []
    guardrails = _brand_guardrails_split(ctx)

    env = env_util.load_env(root)
    fc_key = (env.get("FIRECRAWL_API_KEY") or "").strip()
    apify_key = (env.get("APIFY_API_KEY") or "").strip()

    pulled_bio = ""
    source = "sample_and_profile"
    if fc_key:
        st, raw, _ = _call_fetcher(
            fetcher, "https://api.firecrawl.dev/v1/scrape",
            payload={"url": profile_url, "formats": ["markdown"]},
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {fc_key}"},
            method="POST",
        )
        if 200 <= st < 300:
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                pulled_bio = _clean_text(((parsed.get("data") or {}).get("markdown") or "")[:1000])
                if pulled_bio:
                    source = "firecrawl"
            except ValueError:
                pass
    elif apify_key:
        url = f"https://api.apify.com/v2/acts/apify~instagram-profile-scraper/run-sync-get-dataset-items?token={urllib.parse.quote(apify_key)}"
        st, raw, _ = _call_fetcher(
            fetcher, url,
            payload={"usernames": [handle.lstrip("@")]},
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if 200 <= st < 300:
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                first = parsed[0] if isinstance(parsed, list) and parsed else (parsed if isinstance(parsed, dict) else {})
                pulled_bio = _clean_text(first.get("biography") or first.get("bio") or "")
                if pulled_bio:
                    source = "apify"
            except ValueError:
                pass

    combined_notes = _clean_text(f"{pulled_bio} {sample_notes} {handle}")
    low = combined_notes.lower()

    # Extract creator review style
    hook_speed = "Fast 2s pattern-interrupt" if any(w in low for w in ("quick", "fast", "stop", "scroll", "honest", "wait", "compare")) else "Calm 3-4s story opener"
    humor_warmth = "Playful, dry-wit conversational" if any(w in low for w in ("funny", "joke", "laugh", "sarcas", "rant", "real talk")) else "Warm, grounded friend-to-friend"
    production_feel = "Lo-fi handheld phone camera" if any(w in low for w in ("ugc", "phone", "raw", "morning", "kitchen", "unbox")) else "Clean daylight tabletop aesthetic"

    # Score every catalog SKU to pick best match unless overridden
    note_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", low)}
    sku_scores: list[dict] = []
    for p in catalog:
        p_blob = f"{p.get('name', '')} {p.get('what_it_is', '')} {p.get('key_features', '')} {p.get('who_buys', '')} {p.get('core_benefit', '')} {p.get('positioning_angle', '')}".lower()
        p_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", p_blob)}
        overlap = sorted(note_tokens & p_tokens)
        is_hero = p.get("name", "").lower() == str(prod_data.get("hero_product") or "").lower()
        score = 50 + min(38, len(overlap) * 9) + (8 if is_hero else 0)
        sku_scores.append({
            "name": p["name"],
            "score": min(99, score),
            "overlap_keywords": overlap[:5],
            "price": p.get("price", ""),
        })
    sku_scores.sort(key=lambda x: x["score"], reverse=True)

    if product_override:
        matched_prod = _pick_product(ctx, product_override)
        match_score = 100
        match_rationale = f"Explicitly selected SKU: {matched_prod['name']}."
    elif sku_scores:
        best = sku_scores[0]
        matched_prod = _pick_product(ctx, best["name"])
        match_score = best["score"]
        ov_txt = ", ".join(best["overlap_keywords"]) if best["overlap_keywords"] else "core catalog hero fit"
        match_rationale = f"Top catalog match ({match_score}/100) via creator style and topic overlap ({ov_txt})."
    else:
        matched_prod = _pick_product(ctx)
        match_score = 75
        match_rationale = f"Matched to primary hero product {matched_prod['name']}."

    av = _pick_avatar(ctx)
    pname = _clean_text(matched_prod["name"])
    benefit = _clean_text(matched_prod.get("core_benefit") or (ctx.get("usps") or ["everyday durability"])[0])
    features = _clean_text(matched_prod.get("key_features") or benefit)
    pain = _clean_text((av.get("pain_points") or ["settling for generic options"])[0])

    custom_script = _clean_text(
        f"[0-3s Hook ({hook_speed})] Okay, quick honesty check for anyone still dealing with {pain.lower()}.\n\n"
        f"[3-10s Setup] You know I keep my reviews straightforward, and I wanted to see if {pname} actually holds up past day one.\n\n"
        f"[10-22s Demo] Look closely at the {features.lower()}. In real use, {benefit.lower()}.\n\n"
        f"[22-27s Turn] It is not overnight magic, it is just the first version that stays consistent every morning.\n\n"
        f"[27-32s Soft CTA] Link is in my bio if you want to check {pname} yourself."
    )

    custom_hooks = [
        _clean_text(f"Okay, quick honesty check for anyone still dealing with {pain.lower()}."),
        _clean_text(f"I tested {pname} in my actual daily routine to see if {features.lower()} holds up."),
        _clean_text(f"Before buying another generic option, look at how {pname} handles {pain.lower()}."),
    ]
    talking_points = [
        _clean_text(f"Open with a natural observation in your own words ({humor_warmth.lower()}, {hook_speed.lower()})."),
        _clean_text(f"Show {pname} physically in hand within the first 5 seconds; highlight {features}."),
        _clean_text(f"Deliver the honest turn: underclaim rather than hype, focus on {benefit.lower()}."),
        _clean_text(f"Respect brand guardrails: {'; '.join(guardrails['banned'][:2])}."),
    ]
    deliverables = [
        f"1x 30-35s vertical 9:16 native reel/video featuring {pname} (clean raw + captioned version)",
        "1x 15s hook-variant cutdown for Meta paid amplification",
        "3x high-res still product-in-use frames (4:5)",
        "30-day organic post + paid Meta Spark/Whitelisting ad code",
    ]

    analysis = _clean_obj({
        "id": _new_id("ca"),
        "handle": handle,
        "platform": plat,
        "profile_url": profile_url,
        "source": source,
        "style_profile": {
            "hook_speed": hook_speed,
            "humor_warmth": humor_warmth,
            "production_feel": production_feel,
            "notes_analyzed": combined_notes[:300],
        },
        "matched_product": pname,
        "match_score": match_score,
        "match_rationale": _clean_text(match_rationale),
        "product_scores": sku_scores[:5],
        "hooks": custom_hooks,
        "custom_script": custom_script,
        "talking_points": talking_points,
        "deliverables_checklist": deliverables,
        "guardrails": guardrails,
        "created_at": _now_iso(),
    })

    st = _load_influencers_state(root)
    st["analyses"] = [analysis, *(st.get("analyses") or [])][:50]
    _save_influencers_state(root, st)
    return {"ok": True, "analysis": analysis}


def _num_val(val, default: float) -> float:
    if val is None or val == "":
        return float(default)
    return float(val)


def upsert_deal(root: Path, deal_payload: dict) -> dict:
    """Create or update an influencer deal in the pipeline and compute effective CPM, projected CPA & ROAS."""
    root = Path(root)
    p = dict(deal_payload or {})
    status = str(p.get("status") or "shortlisted").strip().lower()
    if status not in DEAL_STATUSES:
        raise ValueError(f"Invalid deal status '{status}'. Must be one of: {', '.join(DEAL_STATUSES)}")

    handle = str(p.get("handle") or p.get("creator_handle") or "").strip()
    if not handle and not p.get("id"):
        raise ValueError("Creator handle is required for a deal")
    if handle and not handle.startswith("@"):
        handle = "@" + handle

    st = _load_influencers_state(root)
    deals = list(st.get("deals") or [])
    existing = next((d for d in deals if p.get("id") and d.get("id") == p["id"]), None)

    fee = _num_val(p.get("fee"), existing.get("fee") if existing else 0)
    product_cost = _num_val(p.get("product_cost"), existing.get("product_cost") if existing else 0)
    expected_views = max(1, int(_num_val(p.get("expected_views"), existing.get("expected_views") if existing else 15000)))
    projected_revenue = _num_val(p.get("projected_revenue"), existing.get("projected_revenue") if existing else fee * 3.0)

    total_cost = max(0.0, fee + product_cost)
    effective_cpm = round((total_cost / expected_views) * 1000.0, 2) if expected_views > 0 else 0.0
    projected_roas = round(projected_revenue / total_cost, 2) if total_cost > 0 else None
    est_orders = _num_val(p.get("projected_conversions"), existing.get("projected_conversions") if existing else max(1.0, expected_views * 0.002))
    projected_cpa = round(total_cost / max(1.0, est_orders), 2) if total_cost > 0 else 0.0

    deal_id = existing["id"] if existing else _new_id("dl")
    record = _clean_obj({
        "id": deal_id,
        "handle": handle or (existing.get("handle") if existing else "@creator"),
        "creator_name": _clean_text(p.get("creator_name") or (existing.get("creator_name") if existing else "") or handle.lstrip("@")),
        "platform": str(p.get("platform") or (existing.get("platform") if existing else "instagram")),
        "product": _clean_text(p.get("product") or (existing.get("product") if existing else "")),
        "status": status,
        "fee": round(fee, 2),
        "product_cost": round(product_cost, 2),
        "total_cost": round(total_cost, 2),
        "expected_views": expected_views,
        "projected_conversions": round(est_orders, 1),
        "projected_revenue": round(projected_revenue, 2),
        "effective_cpm": effective_cpm,
        "projected_cpa": projected_cpa,
        "projected_roas": projected_roas,
        "deliverables": _clean_text(p.get("deliverables") or (existing.get("deliverables") if existing else "1x 30s Reel + 1x cutdown + 30d whitelisting")),
        "usage_rights_days": int(_num_val(p.get("usage_rights_days"), existing.get("usage_rights_days") if existing else 90)),
        "whitelisting": bool(p.get("whitelisting") if "whitelisting" in p else (existing.get("whitelisting") if existing else True)),
        "notes": _clean_text(p.get("notes") or (existing.get("notes") if existing else "")),
        "contract_id": existing.get("contract_id") if existing else None,
        "created_at": existing["created_at"] if existing else _now_iso(),
        "updated_at": _now_iso(),
    })

    if existing:
        deals = [record if d.get("id") == deal_id else d for d in deals]
    else:
        deals.insert(0, record)

    st["deals"] = deals
    _save_influencers_state(root, st)
    return {"ok": True, "deal": record}


def generate_contract(root: Path, deal_id: str) -> dict:
    """Generate an editable creator usage-rights & whitelisting agreement (Markdown + HTML)."""
    root = Path(root)
    st = _load_influencers_state(root)
    deal = next((d for d in (st.get("deals") or []) if d.get("id") == deal_id), None)
    if not deal:
        raise ValueError(f"Deal '{deal_id}' not found")

    ctx = brand_brain.compile_context(root, "general")
    brand_name = _clean_text(ctx.get("brand_name") or Path(root).name)
    guardrails = _brand_guardrails_split(ctx)
    today = date.today().isoformat()
    usage_days = int(deal.get("usage_rights_days") or 90)
    wl_clause = (
        f"Creator grants {brand_name} paid whitelisting / Partnership Ad access on {deal.get('platform', 'Instagram').title()} for {usage_days} days from asset approval."
        if deal.get("whitelisting", True) else
        "Organic posting only; paid whitelisting requires written add-on approval."
    )

    md = _clean_text(
        f"# Creator Collaboration & Usage Rights Agreement\n\n"
        f"- **Date**: {today}\n"
        f"- **Brand**: {brand_name}\n"
        f"- **Creator**: {deal.get('creator_name')} ({deal.get('handle')}) on {deal.get('platform', 'instagram').title()}\n"
        f"- **Product**: {deal.get('product') or ctx.get('hero_product') or 'Featured Product'}\n"
        f"- **Deal Status**: {deal.get('status')}\n\n"
        "---\n\n"
        "## 1. Deliverables & Timeline\n\n"
        f"- **Scope**: {deal.get('deliverables')}\n"
        "- **Review Window**: Creator submits draft cut prior to posting for factual brand accuracy check (max 1 revision round).\n\n"
        "## 2. Compensation & Milestones\n\n"
        f"- **Creator Fee**: {deal.get('fee'):,.2f} (plus gifted product value {deal.get('product_cost'):,.2f})\n"
        "- **Payment Terms**: 50% upon signed agreement and product dispatch, 50% within 7 business days of final approved deliverables.\n\n"
        "## 3. Usage Rights & Whitelisting\n\n"
        f"- **Paid & Organic Usage**: {brand_name} receives non-exclusive worldwide digital usage rights across Meta, TikTok, and brand landing pages for {usage_days} days from live post date.\n"
        f"- **Whitelisting**: {wl_clause}\n\n"
        "## 4. Brand Guardrails & Disclosure Compliance\n\n"
        "- Creator must include clear paid partnership disclosure (#ad / Paid Partnership label) per platform and regulatory standards.\n"
        + "\n".join(f"- {g}" for g in guardrails["banned"][:4]) + "\n\n"
        "---\n\n"
        "## Signatures\n\n"
        f"- **For {brand_name}**: ___________________________  Date: __________\n"
        f"- **Creator ({deal.get('handle')})**: ___________________________  Date: __________\n"
    )

    # Render clean HTML agreement
    body_lines = []
    for ln in md.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s == "---":
            body_lines.append("<hr/>")
        elif s.startswith("# "):
            body_lines.append(f"<h1>{_html.escape(s[2:])}</h1>")
        elif s.startswith("## "):
            body_lines.append(f"<h2>{_html.escape(s[3:])}</h2>")
        elif s.startswith("- "):
            item_html = re.sub(r"\*\*([^*]+)\*\*", lambda m: f"<strong>{_html.escape(m.group(1))}</strong>", _html.escape(s[2:]))
            body_lines.append(f"<p>&bull; {item_html}</p>")
        else:
            body_lines.append(f"<p>{_html.escape(s)}</p>")

    html_doc = _clean_text(
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{_html.escape(brand_name)} Creator Agreement - {_html.escape(deal.get('handle', ''))}</title>"
        "<style>body{font-family:Arial,Helvetica,sans-serif;max-width:780px;margin:32px auto;color:#111318;line-height:1.55;font-size:14px;padding:0 16px}"
        "h1{font-size:20px;border-bottom:1px solid #e5e7eb;padding-bottom:8px}h2{font-size:15px;margin-top:22px}hr{border:0;border-top:1px solid #e5e7eb;margin:18px 0}</style>"
        f"</head><body>{''.join(body_lines)}</body></html>"
    )

    contract_id = _new_id("ctr")
    contract_rec = _clean_obj({
        "id": contract_id,
        "deal_id": deal_id,
        "handle": deal.get("handle"),
        "filename_md": f"creator-agreement-{_safe_slug(deal.get('handle', ''), 'creator')}.md",
        "filename_html": f"creator-agreement-{_safe_slug(deal.get('handle', ''), 'creator')}.html",
        "contract_md": md,
        "contract_html": html_doc,
        "generated_at": _now_iso(),
    })

    deal["contract_id"] = contract_id
    deal["updated_at"] = _now_iso()
    st["contracts"] = [contract_rec, *(c for c in (st.get("contracts") or []) if c.get("deal_id") != deal_id)][:50]
    _save_influencers_state(root, st)

    brand_brain.log_recent_change(
        root,
        "Creator Contract",
        f"Generated usage-rights agreement for {deal.get('handle')} ({deal.get('product') or brand_name}, {usage_days}d rights)",
    )

    return {
        "ok": True,
        "deal_id": deal_id,
        "contract_id": contract_id,
        "filename_md": contract_rec["filename_md"],
        "filename_html": contract_rec["filename_html"],
        "contract_md": md,
        "contract_html": html_doc,
        "contract": contract_rec,
    }


# ================================================================== 4. MEDIA BUYER IDEA HANDOFF

def import_media_buyer_idea(root: Path, idea: dict, target: str = "auto") -> dict:
    """Route a Media Buyer Next 20 Idea card into Video Pipeline, Static Studio, or Influencers."""
    root = Path(root)
    if not isinstance(idea, dict) or not idea:
        raise ValueError("Campaign idea payload is required")

    tgt = str(target or "auto").strip().lower()
    fmt = f"{idea.get('format', '')} {idea.get('format_kind', '')} {idea.get('aspect_ratio', '')} {idea.get('title', '')}".lower()

    if tgt == "auto":
        if any(k in fmt for k in ("influencer", "creator", "whitelisting", "seed")):
            tgt = "influencer"
        elif any(k in fmt for k in ("video", "reel", "story", "stories", "ugc", "9:16", "motion", "unboxing")):
            tgt = "video"
        else:
            tgt = "static"

    if tgt == "video":
        style = "ugc" if ("ugc" in fmt or "creator" in fmt or "unboxing" in fmt) else "photorealistic"
        proj = create_video_project(
            root,
            source_mode="from_idea",
            title=_clean_text(idea.get("title") or "Media Buyer Video Concept"),
            product=_clean_text(idea.get("category_or_product") or ""),
            avatar_name=_clean_text(((idea.get("avatar") or {}).get("name") if isinstance(idea.get("avatar"), dict) else "") or ""),
            duration_sec=30,
            style=style,
            idea_payload=idea,
        )
        return {
            "ok": True,
            "target": "video",
            "redirect_hash": "#creative-video",
            "created_id": proj["id"],
            "project": proj,
        }

    if tgt == "influencer":
        handle = f"@{_safe_slug(idea.get('category_or_product') or 'creator', 'creator').lower()}_partner"
        av = idea.get("avatar") if isinstance(idea.get("avatar"), dict) else {}
        notes = _clean_text(f"{idea.get('title', '')}. {idea.get('one_line_hook', '')}. {idea.get('angle', '')}. {av.get('psychographics', '')}")
        an = analyze_creator_and_script(
            root,
            handle_or_url=handle,
            platform="instagram",
            sample_notes=notes,
            product_override=_clean_text(idea.get("category_or_product") or ""),
        )
        deal = upsert_deal(root, {
            "handle": handle,
            "creator_name": f"Creator Brief: {_clean_text(idea.get('title') or 'Idea')[:40]}",
            "product": an["analysis"]["matched_product"],
            "status": "discovered",
            "notes": notes,
        })
        return {
            "ok": True,
            "target": "influencer",
            "redirect_hash": "#creative-influencers",
            "created_id": deal["deal"]["id"],
            "project": {"analysis": an["analysis"], "deal": deal["deal"]},
        }

    # static / carousel
    res = generate_static_batch(
        root,
        mode="static_sprint",
        count=5,
        product=_clean_text(idea.get("category_or_product") or "") or None,
        avatar=_clean_text(((idea.get("avatar") or {}).get("name") if isinstance(idea.get("avatar"), dict) else "") or "") or None,
        angle=_clean_text(idea.get("angle") or idea.get("one_line_hook") or ""),
        idea_payload=idea,
        use_ai=False,
    )
    return {
        "ok": True,
        "target": "static",
        "redirect_hash": "#creative-static",
        "created_id": res["batch"]["id"],
        "project": res["batch"],
        "batch": res["batch"],
        "items": res["items"],
    }
