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
  - AI writes, the Brand Brain checks (2 Dec 2026): headlines, primary text, hooks, video and creator scripts and
    Google Ads copy are written by the owner's "copywriting" model through core/engine/ai_writer.py. The Brand Brain
    goes in only as facts and voice notes for the check, never as lines or an angle to reuse. With no model reachable
    the fact-only template writes the copy and the result says so (copy_source, copy_notes).
"""

from __future__ import annotations

import base64
import csv
import html as _html
import inspect
import io
import json
import math
import re
import secrets
import shutil
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

from core import env_util
from core.engine import ai_design, ai_writer, brand_brain, brand_grounding

EM_DASH = "\u2014"

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ALLOWED_MEDIA_EXTS = ALLOWED_IMAGE_EXTS | {".svg", ".mp4", ".mov", ".webm"}

PLATFORMS: tuple[str, ...] = ("meta", "google", "both")
STATIC_PLATFORM_SPECS: dict[str, list[str]] = {
    "meta": ["4:5 feed", "9:16 stories/reels"],
    "google": ["1.91:1 landscape (1200x628)", "1:1 square (1200x1200)", "4:5 portrait (960x1200)"],
    "both": [
        "4:5 feed",
        "9:16 stories/reels",
        "1.91:1 landscape (1200x628)",
        "1:1 square (1200x1200)",
        "4:5 portrait (960x1200)",
    ],
}
VIDEO_PLATFORM_META: dict[str, dict[str, object]] = {
    "meta": {
        "hook_pacing_cue": "Meta 3s visual thumbstop",
        "orientation_hint": "9:16 vertical (Reels / Stories / Feed)",
        "platform_specs": ["9:16 vertical (1080x1920)"],
    },
    "google": {
        "hook_pacing_cue": "YouTube / Demand Gen 5s skip-proof hook",
        "orientation_hint": "16:9 landscape (YouTube In-Stream / PMax) + 9:16 Shorts",
        "platform_specs": ["16:9 landscape (1920x1080)", "9:16 vertical Shorts (1080x1920)", "1:1 square (1080x1080)"],
    },
    "both": {
        "hook_pacing_cue": "Meta 3s visual thumbstop + YouTube / Demand Gen 5s skip-proof hook",
        "orientation_hint": "Dual 9:16 Reels/Shorts + 16:9 YouTube landscape safe framing",
        "platform_specs": ["9:16 vertical (Reels / Shorts)", "16:9 landscape (YouTube / PMax)", "1:1 square (Feed / Demand Gen)"],
    },
}

GOOGLE_CAMPAIGN_TYPES: tuple[str, ...] = (
    "rsa_search",
    "pmax_asset_group",
    "brand_defense",
    "competitor_comparison",
)

STATIC_MODES = ("static_sprint", "recreate_winner", "iterate_winner", "pdp_factory", "photoshoot")
AWARENESS_STAGES = ("Unaware", "Problem Aware", "Solution Aware", "Product Aware", "Most Aware")
MUTATION_AXES: tuple[str, ...] = ("hook", "visual_lever", "avatar", "angle", "offer")

DESIGN_LEVER_KEYS: tuple[str, ...] = (
    "mood",
    "lighting",
    "composition",
    "angle",
    "palette",
    "photography_style",
    "visual_density",
    "typography_style",
)

DESIGN_LEVER_OPTIONS: dict[str, list[str]] = {
    "mood": [
        "Warm Editorial",
        "Crisp Studio Minimal",
        "Candid Documentary",
        "Bold High-Contrast",
        "Calm Ritual",
    ],
    "lighting": [
        "Soft Morning Window",
        "Diffused Studio Softbox",
        "Golden Hour Rim",
        "Overhead Daylight",
        "Crisp Flash Editorial",
    ],
    "composition": [
        "Center Hero Anchor",
        "50/50 Split Contrast",
        "Bento Modular Grid",
        "Rule of Thirds In-Use",
        "Overhead Flatlay",
    ],
    "angle": [
        "Eye-Level Straight",
        "45-Degree Tabletop",
        "Macro Detail Crop",
        "Overhead 90-Degree",
        "Low Hero Tilt",
    ],
    "palette": [
        "Brand Primary Dominant",
        "Warm Neutral Canvas",
        "High-Contrast Accent Pop",
        "Monochrome Tonal",
        "Natural Daylight Neutral",
    ],
    "photography_style": [
        "Clean Packshot",
        "In-Hand Lifestyle",
        "Raw iPhone Native",
        "35mm Editorial Film",
        "Macro Texture Focus",
    ],
    "visual_density": [
        "Minimal Negative Space",
        "Balanced Callout Badges",
        "Structured Bento Density",
        "Headline-Heavy Banner",
    ],
    "typography_style": [
        "Two-Tone Bold Sans",
        "Editorial Serif + Sans",
        "Handwritten Sticky Note",
        "Clean Spec Pill Overlays",
    ],
}

HEADLINE_ANGLE_TYPES: tuple[dict[str, str], ...] = (
    {"id": "problem_first", "label": "Problem-First", "role": "Lead with the specific daily friction the buyer immediately recognizes."},
    {"id": "specific_proof", "label": "Specific Proof", "role": "Anchor on a measurable product spec, customer number, or verified review outcome."},
    {"id": "objection_flip", "label": "Objection Flip", "role": "Turn the #1 pre-purchase hesitation directly into the reason to switch."},
    {"id": "identity_callout", "label": "Identity Callout", "role": "Call out who this buyer is and the standard they hold for their routine."},
    {"id": "direct_benefit", "label": "Direct Benefit", "role": "State the tangible outcome and offer plainly with zero fluff."},
)

VIDEO_FORMAT_PRESETS: dict[str, dict[str, str]] = {
    "realistic_ugc": {
        "id": "realistic_ugc",
        "label": "Realistic AI UGC",
        "style_id": "ugc",
        "summary": "iPhone handheld creator clip with 5-beat natural spine, honest underclaim turn, and soft CTA.",
    },
    "podcast_ad": {
        "id": "podcast_ad",
        "label": "Podcast Ad",
        "style_id": "podcast",
        "summary": "Two-host candid studio dialogue where product proof emerges organically mid-conversation.",
    },
    "talking_object": {
        "id": "talking_object",
        "label": "Talking Object",
        "style_id": "animation_pixar",
        "summary": "First-person 3D animated product POV delivering a tactile story without saying 'you'.",
    },
    "mini_doc_explainer": {
        "id": "mini_doc_explainer",
        "label": "Mini-Doc Explainer",
        "style_id": "cgi_doc",
        "summary": "Mechanism-first 3D/visual explainer teaching why standard options fail before product reveal.",
    },
    "brand_film": {
        "id": "brand_film",
        "label": "Brand Film",
        "style_id": "photorealistic",
        "summary": "35mm tactile craft spot anchored to brand hex palette and sensory close-ups.",
    },
    "ai_satisfying_hook": {
        "id": "ai_satisfying_hook",
        "label": "AI Satisfying Hook",
        "style_id": "ai_satisfying_hook",
        "summary": "Real-time 5s ASMR/visual dopamine pattern-interrupt b-roll (no avatars, no slow-mo).",
    },
}

_STYLE_TO_FORMAT_PRESET: dict[str, str] = {
    "ugc": "realistic_ugc",
    "podcast": "podcast_ad",
    "animation_pixar": "talking_object",
    "cgi_doc": "mini_doc_explainer",
    "photorealistic": "brand_film",
    "claymation": "brand_film",
    "comic_book": "brand_film",
    "ai_satisfying_hook": "ai_satisfying_hook",
}

HOOK_PACK_TACTICS: tuple[str, ...] = ("visual", "voiceover", "ugc", "pattern_interrupt")

# 5-beat natural UGC spine: (plain label, beat_outline key)
UGC_SPINE_BEATS: tuple[tuple[str, str], ...] = (
    ("Hook", "Hook"),
    ("Setup", "Setup"),
    ("Demo", "Demo"),
    ("Turn (honest underclaim)", "Turn"),
    ("Soft CTA", "CTA"),
)

# Strategic creative audit dimensions (plain labels shown to the owner)
AUDIT_HOOK_TYPES: tuple[str, ...] = (
    "Question",
    "Problem callout",
    "Proof or number",
    "Customer voice",
    "Curiosity",
    "Offer",
    "Comparison",
    "Bold statement",
)
AUDIT_FORMATS: tuple[str, ...] = ("Static image", "Video", "Carousel", "Catalog ad")
AUDIT_GAP_FORMATS: tuple[str, ...] = ("Static image", "Video", "Carousel")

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
        "composition": "Modular 2x3 editorial bento grid framing the product at center-left with 4 high-contrast benefit tiles drawn from the product facts, and two-tone headline band at top.",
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
        "composition": "In-use lifestyle crop bleeding to edges with a high-contrast quote card overlay carrying the headline, and subtle corner product lockup.",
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
    {"slot": 2, "type": "Primary Mechanism Callouts", "aspect_ratio": "4:5", "goal": "Answer the main buyer objection with 3 crisp pointer lines and spec callouts."},
    {"slot": 3, "type": "Materials & Build Breakdown", "aspect_ratio": "4:5", "goal": "Macro close-up highlighting material grade, texture, and finish accuracy."},
    {"slot": 4, "type": "Us vs Generic Alternatives", "aspect_ratio": "4:5", "goal": "Side-by-side comparison table vs unbranded generic stand-in."},
    {"slot": 5, "type": "How It Works (3-Step)", "aspect_ratio": "1:1", "goal": "Numbered 1-2-3 visual routine showing effortless daily usage."},
    {"slot": 6, "type": "Dimensions & In-Hand Scale", "aspect_ratio": "4:5", "goal": "Exact size/weight callouts with real-hand reference so size never surprises."},
    {"slot": 7, "type": "Lifestyle In-Use Scene", "aspect_ratio": "4:5", "goal": "Natural home/daily environment showing the product actively used."},
    {"slot": 8, "type": "Customer Words", "aspect_ratio": "4:5", "goal": "Real review quote card paired with authentic product context (no fake portraits)."},
    {"slot": 9, "type": "Care & Materials", "aspect_ratio": "1:1", "goal": "Clean grid of care and material details taken from the product facts."},
    {"slot": 10, "type": "Unboxing & What's Included", "aspect_ratio": "4:5", "goal": "Flatlay of outer packaging, protective inserts, and every included item."},
    {"slot": 11, "type": "Objection & Care FAQ Card", "aspect_ratio": "1:1", "goal": "Top 3 pre-purchase questions answered concisely with clean iconography."},
    {"slot": 12, "type": "Bundle & Gift Value Frame", "aspect_ratio": "4:5", "goal": "Full set/gift presentation showing what comes in the box."},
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
    "ai_satisfying_hook": {
        "id": "ai_satisfying_hook",
        "label": "AI Satisfying Hook",
        "tagline": "Hyper-realistic real-time brand-world b-roll dopamine pattern interrupt (no avatars, no slow-mo).",
        "visual_bible": (
            "Hyper-realistic real-time tactile photography in the brand's physical world, natural speed motion, "
            "visible material textures, crisp specular highlights, zero avatars, zero talking heads."
        ),
        "camera_rules": "Macro orbit, steady lateral track, or tactile drop/pour reveal in continuous real-time motion, 9:16 vertical.",
        "lighting_rules": "Natural directional window light or warm golden-hour rim light with realistic lens reflections.",
        "audio_rules": "Pure diegetic ASMR product sounds (pour, click, surface tap, crisp wrap peel), zero voiceover, zero music bed.",
        "negative_prompt": "avatars, talking heads, slow motion, slo-mo, time-lapse, subtitles, logos, plastic CGI",
        "banned_words": ["slow motion", "slo-mo", "slowed", "time-lapse", "frozen in time", "cinematic"],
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


def _cut(val: str, max_chars: int) -> str:
    """Shorten copy at a word boundary so no word is cut in half."""
    s = str(val or "").strip()
    if len(s) <= max_chars:
        return s
    head = s[:max_chars + 1]
    sp = head.rfind(" ")
    out = head[:sp] if sp >= max_chars // 2 else s[:max_chars]
    return out.rstrip(" ,.;:-")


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
        except Exception as exc:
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
    except Exception as exc:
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

def _product_name_only(val: str) -> str:
    """Drop the notes a brand file puts after a product name: price, units, brackets."""
    s = _clean_text(val)
    cut = re.split(r"\s*[,(|]\s*|\s+-\s+", s, maxsplit=1)[0].strip()
    return cut if len(cut) >= 3 else s


def _looks_like_menu_text(val: str) -> bool:
    """Scraped store navigation ("Earrings Chains Rings Bracelets Nosepins") is not an offer or a proof point."""
    run = 0
    for w in str(val or "").split():
        if w[:1].isupper() and w[1:].islower() and w.isalpha():
            run += 1
            if run >= 4:
                return True
        else:
            run = 0
    return False


def _is_button_label(val: str) -> bool:
    """A real call to action: 1 to 4 words, starts with a letter, no numbers or prices."""
    s = str(val or "").strip()
    return bool(s) and s[0].isalpha() and not re.search(r"\d", s) and 1 <= len(s.split()) <= 4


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
            "core_benefit": (ctx.get("usps") or [_clean_text(product_name)])[0],
            "positioning_angle": (ctx.get("key_phrases") or [_clean_text(product_name)])[0],
        }

    if hero_name:
        hero_low = hero_name.lower()
        for p in catalog:
            if p.get("name", "").strip().lower() == hero_low:
                return p
        # Brand files often add notes to the hero cell ("Bracelet, Rs 19,520 (53 units...)"): match on the name.
        named = [p for p in catalog if p.get("name", "").strip() and hero_low.startswith(p["name"].strip().lower())]
        if named:
            return max(named, key=lambda p: len(p["name"]))
        hero_name = _product_name_only(hero_name)
    if catalog:
        return catalog[0]
    fallback_name = hero_name or f"{ctx.get('brand_name') or 'Brand'} Core Product"
    fallback_what = (ctx.get("diagnosis") or {}).get("about") or fallback_name
    return {
        "name": fallback_name,
        "price": products.get("price_range") or "",
        "url": ctx.get("store_url") or "",
        "what_it_is": fallback_what,
        "key_features": ", ".join((ctx.get("usps") or [])[:2]),
        "who_buys": (ctx.get("avatars") or [{}])[0].get("name", "Core buyers"),
        "core_benefit": (ctx.get("usps") or [fallback_what])[0],
        "positioning_angle": (ctx.get("key_phrases") or [fallback_what])[0],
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
            "pain_points": [],
            "emotional_driver": "Confidence in a reliable daily upgrade",
            "objections": [],
            "tone": (ctx.get("voice") or {}).get("personality") or "Clear, candid, grounded",
            "hooks": list(ctx.get("key_phrases") or []),
        }
    if avatars:
        return avatars[0]
    return {
        "name": "Core Buyer",
        "role": "Primary store customer",
        "pain_points": [],
        "emotional_driver": "Calm confidence in daily routine",
        "objections": [],
        "tone": (ctx.get("voice") or {}).get("personality") or "Clear, trustworthy, direct",
        "hooks": list(ctx.get("key_phrases") or []),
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
            import duckdb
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
        except Exception:
            pass
    return signals


# ------------------------------------------------------------------ Brand-Truth Grounding, RAG & Receipt Helpers

def _get_grounding_and_rag(
    root: Path,
    desk_query: str,
    product: str | None = None,
    avatar: str | None = None,
) -> tuple[dict, dict]:
    """Build Brand Grounding Packet and retrieve creative Playbook Cards lazily (graceful fallback)."""
    root = Path(root)
    grounding = brand_grounding.build_grounding_packet(
        root,
        product_name=product,
        avatar_name=avatar,
    )
    rag_res: dict = {"ok": False, "cards": [], "citations": [], "prompt_block": ""}
    try:
        from core.knowledge import desk_rag

        fn = getattr(desk_rag, "retrieve_for_desk", None)
        if fn is not None:
            raw_rag = fn(root, "creative", _clean_text(desk_query or "creative hooks"), limit=4)
            if isinstance(raw_rag, dict):
                rag_res = _clean_obj(raw_rag)
    except Exception:
        pass
    return _clean_obj(grounding), rag_res


def _collect_truth_sources(
    grounding: dict | None,
    rag_res: dict | None = None,
    extra: list[str] | None = None,
) -> list[str]:
    g = grounding if isinstance(grounding, dict) else {}
    cov = g.get("coverage") if isinstance(g.get("coverage"), dict) else {}
    sources: list[str] = []
    if cov.get("brand_brain_files", 0) > 0 or g.get("brand_name"):
        sources.append("brand_brain")
    if g.get("winning_headlines") or g.get("winning_bodies") or cov.get("ad_copy_samples", 0) > 0:
        sources.append("ad_copy_repo")
    if g.get("customer_quotes"):
        sources.append("customer_quotes")
    if g.get("reference_scripts"):
        sources.append("reference_scripts")
    ci = g.get("creative_intelligence") or {}
    if ci.get("synthesis") or cov.get("creative_tags", 0) > 0:
        sources.append("creative_analysis")
    sf = g.get("storefront") or {}
    if cov.get("site_snapshot", 0) > 0 or sf.get("offers") or sf.get("trust_signals"):
        sources.append("storefront_snapshot")
    if g.get("experiment_winners"):
        sources.append("experiment_winners")
    vi = g.get("visual_identity") or {}
    if vi.get("hexes"):
        sources.append("visual_identity")
    if (rag_res or {}).get("cards"):
        sources.append("desk_rag")
    for ex in extra or []:
        if ex and ex not in sources:
            sources.append(_clean_text(ex))
    return sources


def _sanitize_for_grounding(text: str, grounding: dict | None = None) -> str:
    """Clean em dashes and replace any Brand Brain banned words/claims before slop linting."""
    s = _clean_text(text)
    if not s:
        return ""
    vf = (grounding or {}).get("voice_fingerprint") if isinstance(grounding, dict) else {}
    banned_words = list((vf or {}).get("banned_words") or [])
    banned_claims = list((vf or {}).get("banned_claims") or [])
    safe_map = {
        "cheap": "generic",
        "plastic": "flimsy",
        "unbreakable": "durable",
        "miracle": "tested",
        "miracle insulation": "long-hold insulation",
        "overnight": "day-one",
        "guarantee": "assurance",
    }
    low = s.casefold()
    for term in [*banned_claims, *banned_words]:
        tok = _clean_text(term)
        # Skip the regex when the term is not in the text at all (this runs thousands of times per batch).
        if not tok or len(tok) < 2 or tok.casefold() not in low:
            continue
        rep = safe_map.get(tok.lower(), "dependable")
        s = re.sub(rf"(?i)\b{re.escape(tok)}\b", rep, s)
        low = s.casefold()
    return _clean_text(s)


def _clean_text_unit(text: str, grounding: dict | None = None) -> str:
    s = _sanitize_for_grounding(text, grounding)
    if not s:
        return ""
    cleaned, _ = brand_grounding.clean_slop_copy(s, grounding=grounding)
    return _clean_text(cleaned)


def _clean_and_receipt(
    parts: list[str],
    grounding: dict,
    rag_res: dict | None = None,
    *,
    baseline_used: str = "",
    extra_sources: list[str] | None = None,
) -> tuple[list[str], dict]:
    """Sanitize copy fragments, enforce clean_slop_copy, and build grounding_receipt."""
    cleaned_parts = [_clean_text_unit(p, grounding) for p in parts]
    combined = "\n".join(p for p in cleaned_parts if p)
    if combined:
        combined_clean, report = brand_grounding.clean_slop_copy(combined, grounding=grounding)
        if not report.get("passed"):
            # Re-sanitize banned terms if any leaked and re-lint once cleanly
            combined_clean = _sanitize_for_grounding(combined_clean, grounding)
            combined_clean, report = brand_grounding.clean_slop_copy(combined_clean, grounding=grounding)
    else:
        report = {"score": 100, "passed": True, "violations": [], "grounding_hits": [], "suggestion": "Clean."}

    rag_cards = [
        str(c.get("id") or "")
        for c in ((rag_res or {}).get("cards") or [])
        if isinstance(c, dict) and c.get("id")
    ]
    receipt = _clean_obj({
        "score": int(report.get("score", 100)),
        "passed": bool(report.get("passed", True)),
        "violations": list(report.get("violations") or []),
        "grounding_hits": list(report.get("grounding_hits") or []),
        "truth_sources": _collect_truth_sources(grounding, rag_res, extra_sources),
        "baseline_used": _clean_text(baseline_used or grounding.get("brand_name") or "Brand Brain"),
        "rag_cards": rag_cards,
    })
    return cleaned_parts, receipt


def _grounding_materials(
    grounding: dict,
    prod: dict,
    av: dict,
    angle_text: str = "",
) -> dict:
    """Extract sanitized brand-truth pools (quotes, hooks, winning headlines, specs, offers, scripts)."""
    def _clean_list(items: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in items:
            c = _sanitize_for_grounding(raw, grounding)
            if not c:
                continue
            k = c.lower()
            if k not in seen:
                seen.add(k)
                out.append(c)
        return out

    raw_quotes = []
    raw_pains = []
    raw_rebuttals = []
    for q in grounding.get("customer_quotes") or []:
        if not isinstance(q, dict):
            continue
        qt = q.get("type")
        txt = str(q.get("text") or "").strip('"')
        if qt == "quote" and txt:
            raw_quotes.append(txt)
        elif qt == "pain_point" and txt:
            raw_pains.append(txt)
        elif qt == "objection":
            if q.get("rebuttal"):
                raw_rebuttals.append(str(q["rebuttal"]))
            elif txt:
                raw_pains.append(txt)

    for q in av.get("quotes") or []:
        raw_quotes.append(str(q).strip('"'))
    for pp in av.get("pain_points") or []:
        raw_pains.append(str(pp))
    for obj in av.get("objections") or []:
        if isinstance(obj, dict) and obj.get("rebuttal"):
            raw_rebuttals.append(str(obj["rebuttal"]))

    sf = grounding.get("storefront") or {}
    ref_scripts = grounding.get("reference_scripts") or []
    exp_winners = grounding.get("experiment_winners") or []
    win_headlines = _clean_list(list(grounding.get("winning_headlines") or []))
    win_hooks = _clean_list(
        [
            *(grounding.get("winning_hooks") or []),
            *[s.get("hook") or "" for s in ref_scripts if isinstance(s, dict)],
            *(av.get("hooks") or []),
        ]
    )
    win_bodies = _clean_list(
        [
            *(grounding.get("winning_bodies") or []),
            *[s.get("script_text") or "" for s in ref_scripts if isinstance(s, dict)],
        ]
    )
    offers = [x for x in _clean_list(list(sf.get("offers") or [])) if not _looks_like_menu_text(x)]
    trust = [x for x in _clean_list(list(sf.get("trust_signals") or [])) if not _looks_like_menu_text(x)]
    ctas = [c for c in _clean_list(list(grounding.get("real_cta_verbs") or [])) if _is_button_label(c)]
    usps = _clean_list(list(grounding.get("usps") or []))
    phrases = _clean_list(list(grounding.get("key_phrases") or []))
    quotes = _clean_list(raw_quotes)
    pains = _clean_list(raw_pains)
    rebuttals = _clean_list(raw_rebuttals)

    pname = _sanitize_for_grounding(_product_name_only(prod.get("name") or "") or "Featured Product", grounding)
    benefit = _sanitize_for_grounding(
        prod.get("core_benefit") or (usps[0] if usps else (prod.get("what_it_is") or pname)),
        grounding,
    )
    features = _sanitize_for_grounding(
        prod.get("key_features") or (usps[1] if len(usps) > 1 else benefit),
        grounding,
    )
    positioning = _sanitize_for_grounding(
        prod.get("positioning_angle") or (phrases[0] if phrases else benefit),
        grounding,
    )
    focus = _sanitize_for_grounding(angle_text or positioning or benefit, grounding)
    driver = _sanitize_for_grounding(av.get("emotional_driver") or "dependable daily confidence", grounding)

    exp_notes = _clean_list(
        [
            f"{w.get('title', '')} ({w.get('takeaway', '')})".strip(" ()")
            for w in exp_winners
            if isinstance(w, dict) and (w.get("title") or w.get("takeaway"))
        ]
    )

    return {
        "brand_name": _clean_text(grounding.get("brand_name") or "Studio"),
        "pname": pname,
        "price": _clean_text(prod.get("price") or ""),
        "what": _sanitize_for_grounding(prod.get("what_it_is") or pname, grounding),
        "features": features,
        "benefit": benefit,
        "positioning": positioning,
        "focus": focus,
        "driver": driver,
        "avatar_name": _clean_text(av.get("name") or "Core Buyer"),
        "avatar_role": _clean_text(av.get("role") or "Daily Buyer"),
        "win_headlines": win_headlines,
        "win_hooks": win_hooks,
        "win_bodies": win_bodies,
        "quotes": quotes,
        "pains": pains or [f"routine friction around {pname}"],
        "rebuttals": rebuttals or [trust[0] if trust else _sanitize_for_grounding(prod.get("what_it_is") or pname, grounding)],
        "offers": offers,
        "trust": trust,
        "ctas": ctas or ["Shop Now", "See Specs", "Explore Collection", "Order Direct"],
        "usps": usps,
        "phrases": phrases,
        "exp_notes": exp_notes,
        "ref_scripts": ref_scripts,
    }


# ================================================================== AI WRITES, THE BRAND BRAIN CHECKS (2 Dec 2026)
# The copy below is written by the owner's "copywriting" model (core/engine/ai_writer.py). The Brand Brain is passed
# in only as FACTS (products, prices, real reviews, approved offers, policies) and VOICE (tone, banned words and
# claims) for the check. Past winning headlines, hooks and taglines are not handed to the writer as lines to reuse.
# The template writers above stay as the fallback when no model answers, and the result is labelled either way.

def _ai_writer_from_caller(ai_caller):
    """Older callers and tests pass ai_caller(prompt) -> dict | str. ai_writer wants writer(system, prompt) -> str."""
    if ai_caller is None:
        return None

    def _writer(_system: str, prompt: str) -> str:
        res = ai_caller(prompt)
        if isinstance(res, (dict, list)):
            return json.dumps(res, ensure_ascii=False)
        return str(res or "")

    return _writer


def _split_claims(items) -> list[str]:
    """Banned-claim notes as short phrases the hard check can match ("unbreakable or miracle insulation" -> two)."""
    out: list[str] = []
    for raw in items or []:
        for part in re.split(r"\s+or\s+|[,;/]", _clean_text(raw)):
            p = part.strip().strip(".\"'*").strip()
            if len(p) >= 4 and p.lower() not in [x.lower() for x in out]:
                out.append(p)
    return out


def _product_fact(p: dict) -> dict:
    keys = ("name", "price", "what_it_is", "key_features", "core_benefit", "who_buys")
    return {k: _clean_text(p.get(k)) for k in keys if _clean_text((p or {}).get(k))}


def _creative_facts(ctx: dict, prod: dict, av: dict | None = None, grounding: dict | None = None,
                    extra: dict | None = None) -> tuple[dict, bool]:
    """The Brand Brain as facts only. Returns (facts, offer_ok): offers count as approved only when the store or the
    products file lists them."""
    g = grounding if isinstance(grounding, dict) else {}
    products = ctx.get("products") or {}
    catalog = products.get("catalog") or []
    known_avatars = {str(a.get("name") or "").strip().lower() for a in (ctx.get("avatars") or []) if isinstance(a, dict)}
    reviews: list[str] = []
    for q in g.get("customer_quotes") or []:
        if isinstance(q, dict) and q.get("type") == "quote" and q.get("text"):
            reviews.append(_clean_text(q["text"]))
    buyer: dict = {}
    if av and str(av.get("name") or "").strip().lower() in known_avatars:
        reviews.extend(_clean_text(q) for q in (av.get("quotes") or []))
        buyer = {
            "name": _clean_text(av.get("name")),
            "who": _clean_text(av.get("role")),
            "pains": [_clean_text(x) for x in (av.get("pain_points") or [])][:4],
            "wants": _clean_text(av.get("emotional_driver")),
            "worries_and_answers": [
                {"worry": _clean_text(o.get("objection")), "answer": _clean_text(o.get("rebuttal"))}
                for o in (av.get("objections") or [])[:3] if isinstance(o, dict)
            ],
        }
    sf = g.get("storefront") or {}
    offers = [_clean_text(x) for x in [*(sf.get("offers") or []), *(products.get("bundles_offers") or [])]
              if _clean_text(x) and not _looks_like_menu_text(x)]
    trust = [_clean_text(x) for x in (sf.get("trust_signals") or []) if _clean_text(x) and not _looks_like_menu_text(x)]
    seen: set[str] = set()
    reviews = [r for r in reviews if r and not (r.lower() in seen or seen.add(r.lower()))][:8]
    facts = {
        "brand": _clean_text(ctx.get("brand_name") or g.get("brand_name") or ""),
        "store_url": _clean_text(ctx.get("store_url") or ""),
        "product": _product_fact(prod),
        "other_products": [_product_fact(p) for p in catalog
                           if str(p.get("name") or "").lower() != str(prod.get("name") or "").lower()][:6],
        "price_range": _clean_text(products.get("price_range") or ""),
        "product_claims": [_clean_text(u) for u in (ctx.get("usps") or []) if _clean_text(u)],
        "real_customer_reviews": reviews,
        "buyer": buyer,
        "approved_offers": list(dict.fromkeys(offers))[:6],
        "store_promises": list(dict.fromkeys(trust))[:6],
    }
    facts.update(extra or {})
    return facts, bool(facts["approved_offers"])


def _creative_voice(ctx: dict, grounding: dict | None = None, extra_banned_words=()) -> tuple[dict, list[str], list[str]]:
    """How the brand sounds and what it never says: a check on the draft, not a script."""
    g = grounding if isinstance(grounding, dict) else {}
    vf = g.get("voice_fingerprint") or {}
    v = ctx.get("voice") or {}
    guard = _brand_guardrails_split(ctx)
    voice = {
        "personality": _clean_text(vf.get("personality") or v.get("personality") or ""),
        "writes_like": _clean_text(vf.get("writes_like") or v.get("writes_like") or ""),
        "do": list(v.get("dos") or vf.get("dos") or [])[:8],
        "do_not": list(dict.fromkeys([*(vf.get("donts") or v.get("donts") or []), *guard["banned"]]))[:12],
    }
    banned_words = list(dict.fromkeys([*(vf.get("banned_words") or []), *[str(w) for w in extra_banned_words]]))
    banned_claims = _split_claims([*(vf.get("banned_claims") or []), *_extract_banned_claim_tokens(guard)])
    return voice, banned_words, banned_claims


def _write_creative_copy(
    root: Path,
    *,
    job: str,
    brief: str,
    schema: str,
    ctx: dict,
    prod: dict,
    av: dict | None = None,
    grounding: dict | None = None,
    extra_facts: dict | None = None,
    extra_banned_words=(),
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
    max_tokens: int = 6000,
) -> dict:
    """One AI draft, checked against the Brand Brain and repaired once. Lines still wrong are blanked (drop_open) and
    listed in notes; the caller fills or drops them. {ok, data, model, notes, brand_check, error}."""
    if not use_ai:
        return {"ok": False, "error": "AI writing was switched off for this run"}
    facts, offer_ok = _creative_facts(ctx, prod, av, grounding, extra_facts)
    voice, banned_words, banned_claims = _creative_voice(ctx, grounding, extra_banned_words)
    res = ai_writer.write_checked(
        root,
        job=job,
        brief=brief,
        facts=facts,
        voice=voice,
        schema=schema,
        offer_ok=offer_ok,
        banned_words=banned_words,
        banned_claims=banned_claims,
        writer=_ai_writer_from_caller(ai_caller),
        checker=checker,
        max_tokens=max_tokens,
    )
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "the writer gave no draft", "model": res.get("model") or ""}
    data = res["data"]
    open_issues = res.get("open_issues") or []
    notes = ai_writer.drop_open(data, open_issues)
    return {
        "ok": True,
        "data": data,
        "model": res.get("model") or "",
        "notes": notes,
        "brand_check": {
            "checked_by": list(res.get("checked_by") or []),
            "issues_found": int(res.get("issues_found") or 0),
            "issues_fixed": int(res.get("issues_fixed") or 0),
            "lines_taken_out": len({i["field"] for i in open_issues}),
        },
    }


def _copy_label(res: dict | None, extra_notes: list[str] | None = None, *, used_ai: bool | None = None) -> dict:
    """copy_source "ai" with the model and check notes, or "template" with a plain reason."""
    res = res or {}
    ok = bool(res.get("ok")) if used_ai is None else bool(used_ai and res.get("ok"))
    extra = [n for n in (extra_notes or []) if n]
    if ok:
        return {"copy_source": "ai", "copy_model": res.get("model") or "",
                "copy_notes": [*(res.get("notes") or []), *extra], "brand_check": res.get("brand_check")}
    why = res.get("error") or ("every AI line was taken out by the Brand Brain check" if res.get("ok") else "no model answered")
    return {"copy_source": "template", "copy_model": "",
            "copy_notes": [f"Written from the fact-only template, not by AI ({why}). Read it before you use it.",
                           *(res.get("notes") or []), *extra],
            "brand_check": None}


def _ai_rows(data, key: str) -> list[dict]:
    rows = (data or {}).get(key) if isinstance(data, dict) else None
    return [r for r in (rows or []) if isinstance(r, dict)]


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
    # This screen shows grounding only, so the playbook card search is skipped.
    grounding = _clean_obj(brand_grounding.build_grounding_packet(root))
    st = _load_static_state(root)
    assets = brand_brain.sync_assets_index(root)
    env = env_util.load_env(root)
    latest_headlines = _read_json(_desk_dir(root) / "headline_angles.json", None)
    latest_audit = _read_json(_desk_dir(root) / "strategic_audit.json", None)
    return {
        "brand_name": ctx["brand_name"],
        "brain_hash": ctx["brain_hash"],
        "colors": _brand_palette(ctx),
        "guardrails": _brand_guardrails_split(ctx),
        "products": ctx["products"].get("catalog") or [],
        "hero_product": ctx["hero_product"],
        "avatars": ctx["avatars"] or [],
        "winning_ads": (ctx["winning_ads"] or {}).get("ads") or [],
        "winning_headlines": grounding.get("winning_headlines") or [],
        "design_lever_options": DESIGN_LEVER_OPTIONS,
        "mutation_axes": list(MUTATION_AXES),
        "grounding_coverage": grounding.get("coverage") or {},
        "latest_headline_angles": latest_headlines,
        "latest_strategic_audit": latest_audit,
        "assets": assets,
        "batches": st.get("batches") or [],
        "items": st.get("items") or [],
        "updated_at": st.get("updated_at"),
        "providers": {
            "gemini_imagen": bool(env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")),
            "openai_gpt_image": bool(env.get("OPENAI_API_KEY")),
        },
    }


def _resolve_design_levers(
    design_levers: dict | None,
    grounding: dict | None,
    idx: int,
    *,
    mutate_lever: bool = False,
) -> tuple[dict[str, str], str]:
    """Resolve all 8 Visual Design Levers, locking user selections and rotating flexible slots."""
    raw = design_levers if isinstance(design_levers, dict) else {}
    dists = (((grounding or {}).get("creative_intelligence") or {}).get("tags_v2") or {}).get("distributions") or {}
    dist_defaults = {
        "lighting": ((dists.get("lighting") or [{}])[0]).get("value"),
        "palette": ((dists.get("colour_mood") or [{}])[0]).get("value"),
        "photography_style": ((dists.get("shoot_style") or [{}])[0]).get("value"),
    }
    resolved: dict[str, str] = {}
    unlocked: list[str] = []
    for k in DESIGN_LEVER_KEYS:
        val = _clean_text(raw.get(k) or "")
        if val and val.lower() not in ("auto", "default", "any"):
            resolved[k] = val
        else:
            unlocked.append(k)
            opts = DESIGN_LEVER_OPTIONS[k]
            hint = _clean_text(dist_defaults.get(k) or "").replace("_", " ").title()
            if idx == 0 and hint and not mutate_lever:
                resolved[k] = hint
            else:
                resolved[k] = opts[idx % len(opts)]

    mutated_note = ""
    if mutate_lever:
        target_pool = unlocked or list(DESIGN_LEVER_KEYS)
        mut_key = target_pool[idx % len(target_pool)]
        opts = DESIGN_LEVER_OPTIONS[mut_key]
        resolved[mut_key] = opts[(idx + 1) % len(opts)]
        mutated_note = f"{mut_key}: {resolved[mut_key]}"
    return _clean_obj(resolved), _clean_text(mutated_note)


def _collect_winner_baselines(root: Path, ctx: dict, grounding: dict) -> list[dict]:
    """Aggregate winner baselines from winning-ads.md, ad_copy_repo.json, DuckDB, reference scripts & experiments."""
    out: list[dict] = []
    seen: set[str] = set()

    def _add(item: dict) -> None:
        title = _clean_text(item.get("title") or item.get("headline") or "")
        hook = _clean_text(item.get("hook") or item.get("headline") or "")
        key = f"{title.lower()}::{hook.lower()}"
        if not (title or hook) or key in seen:
            return
        seen.add(key)
        out.append(_clean_obj(item))

    for w in (ctx.get("winning_ads") or {}).get("ads") or []:
        if isinstance(w, dict):
            _add({
                "title": w.get("title") or "Historical Winner",
                "format": w.get("format") or "Static",
                "hook": w.get("hook") or w.get("headline") or "",
                "primary_text": w.get("why_worked") or "",
                "visual": w.get("visual") or "",
                "why_worked": w.get("why_worked") or "",
                "takeaway": w.get("takeaway") or "",
                "source": "winning_ads",
            })

    repo = _read_json(Path(root) / "playbooks" / "ad_copy_repo.json", {})
    repo_items = repo.get("items") if isinstance(repo, dict) else []
    for ad in sorted(
        [x for x in (repo_items or []) if isinstance(x, dict)],
        key=lambda a: (float(a.get("roas") or 0), float(a.get("spend") or 0)),
        reverse=True,
    )[:8]:
        _add({
            "title": ad.get("ad_name") or ad.get("headline") or "Top Ads Manager Winner",
            "format": ad.get("format") or "Static",
            "hook": ad.get("headline") or brand_grounding._first_hook_line(ad.get("primary_text") or ""),
            "primary_text": ad.get("primary_text") or "",
            "visual": f"Proven {ad.get('format') or 'ad'} layout for {ad.get('campaign_name') or 'core offer'}",
            "why_worked": f"{ad.get('roas') or 0}x ROAS across {ad.get('purchases') or 0} purchases",
            "takeaway": ad.get("primary_text") or ad.get("headline") or "",
            "source": "ad_copy_repo",
        })

    for db_ad in brand_grounding._read_duckdb_ad_copy(root, limit=8):
        _add({
            "title": db_ad.get("ad_name") or db_ad.get("headline") or "DuckDB Winner",
            "format": db_ad.get("format") or "Static",
            "hook": db_ad.get("headline") or brand_grounding._first_hook_line(db_ad.get("primary_text") or ""),
            "primary_text": db_ad.get("primary_text") or "",
            "visual": f"Warehouse top performer ({db_ad.get('format') or 'ad'})",
            "why_worked": f"{db_ad.get('roas') or 0}x ROAS in warehouse insights",
            "takeaway": db_ad.get("primary_text") or "",
            "source": "duckdb",
        })

    for exp in grounding.get("experiment_winners") or []:
        if isinstance(exp, dict):
            _add({
                "title": exp.get("title") or "Experiment Winner",
                "format": "Experiment Winner",
                "hook": exp.get("angle") or exp.get("title") or "",
                "primary_text": exp.get("takeaway") or "",
                "visual": "Proven recursive experiment winner layout",
                "why_worked": exp.get("takeaway") or "Verified lift in experiment log",
                "takeaway": exp.get("takeaway") or "",
                "source": "experiment_winners",
            })

    for idx_h, hl in enumerate(grounding.get("winning_headlines") or []):
        _add({
            "title": f"Proven Headline #{idx_h + 1}: {_short_phrase(hl, 6)}",
            "format": "Static",
            "hook": hl,
            "primary_text": (grounding.get("winning_bodies") or [""])[idx_h % max(1, len(grounding.get("winning_bodies") or [""]))],
            "visual": "High-contrast headline frame grounded in historical copy",
            "why_worked": "Extracted from brand winning headlines corpus",
            "takeaway": hl,
            "source": "winning_headlines",
        })

    return out


def _static_copy_for_stage(
    stage: str,
    product: dict,
    avatar: dict,
    angle_text: str,
    usps: list[str],
    phrases: list[str],
    idx: int,
    *,
    grounding: dict | None = None,
    baseline_ad: dict | None = None,
    mutation_axis: str | None = None,
    mats_cache: dict | None = None,
) -> tuple[str, str, str, str]:
    g = grounding if isinstance(grounding, dict) else {}
    # One batch reuses the same grounding and product, so the pools are built once per buyer and angle.
    key = (id(avatar), angle_text)
    mats = mats_cache.get(key) if mats_cache is not None else None
    if mats is None:
        mats = _grounding_materials(g, product, avatar, angle_text)
        if mats_cache is not None:
            mats_cache[key] = mats
    pname = mats["pname"]
    pain = mats["pains"][idx % len(mats["pains"])]
    driver = mats["driver"]
    benefit = mats["benefit"]
    features = mats["features"]
    rebuttal = mats["rebuttals"][idx % len(mats["rebuttals"])]
    quote = mats["quotes"][idx % len(mats["quotes"])] if mats["quotes"] else ""
    focus = mats["focus"]
    win_hl = mats["win_headlines"][idx % len(mats["win_headlines"])] if mats["win_headlines"] else ""
    win_hook = mats["win_hooks"][idx % len(mats["win_hooks"])] if mats["win_hooks"] else ""
    win_body = mats["win_bodies"][idx % len(mats["win_bodies"])] if mats["win_bodies"] else ""
    offer = mats["offers"][idx % len(mats["offers"])] if mats["offers"] else ""
    trust_sig = mats["trust"][idx % len(mats["trust"])] if mats["trust"] else ""
    exp_note = mats["exp_notes"][idx % len(mats["exp_notes"])] if mats["exp_notes"] else ""
    cta_pick = mats["ctas"][idx % len(mats["ctas"])] if mats["ctas"] else "Shop Now"

    if baseline_ad and mutation_axis:
        base_hl = _sanitize_for_grounding(baseline_ad.get("hook") or win_hl or pname, g)
        base_body = _sanitize_for_grounding(baseline_ad.get("primary_text") or baseline_ad.get("takeaway") or focus, g)
        if mutation_axis == "visual_lever":
            hl = base_hl or f"{pname}: {mats['positioning']}"
            sub = _cut(quote, 96) if quote else f"{benefit}. {features[:64]}."
            body = base_body if len(base_body) > 12 else f"{pname} holds steady with {features.lower()} and {rebuttal.lower()}."
            cta = cta_pick
            return _clean_text_unit(hl, g), _clean_text_unit(sub, g), _clean_text_unit(body, g), _clean_text(cta)
        if mutation_axis == "hook":
            hook_cand = win_hook or quote or f"Why {pname} stops {_cut(pain.lower(), 55)}"
            hl = hook_cand if idx % 2 == 0 else (win_hl or f"{_short_phrase(pain, 7)} solved by {pname}")
            sub = f"Built around {features[:72]}."
            body = base_body or f"{benefit}. {rebuttal}."
            cta = cta_pick
            return _clean_text_unit(hl, g), _clean_text_unit(sub, g), _clean_text_unit(body, g), _clean_text(cta)
        if mutation_axis == "offer":
            hl = base_hl or f"{pname}: {benefit}"
            offer_line = offer or trust_sig or rebuttal
            price_bit = f" at {mats['price']}" if mats["price"] else ""
            sub = f"{offer_line}{price_bit}."
            body = f"{base_body} {rebuttal}." if base_body else f"{benefit}. {rebuttal}."
            cta = mats["ctas"][(idx + 1) % len(mats["ctas"])] if mats["ctas"] else "Order Direct"
            return _clean_text_unit(hl, g), _clean_text_unit(sub, g), _clean_text_unit(body, g), _clean_text(cta)
        if mutation_axis == "avatar":
            hl = f"For {mats['avatar_name'].replace('The ', '')}: {_short_phrase(quote or win_hook or benefit, 8)}"
            sub = f"{pain}. Built for {driver.lower()}."
            body = f"{pname} pairs {features.lower()} with {rebuttal.lower()}."
            cta = cta_pick
            return _clean_text_unit(hl, g), _clean_text_unit(sub, g), _clean_text_unit(body, g), _clean_text(cta)

    if stage == "Unaware":
        hl = win_hook or f"Why {_short_phrase(pain, 7).lower()} keeps happening"
        sub = f"What changes when {_cut(features.lower(), 72)}."
        body = _cut(win_body, 150) if win_body else f"Switching to {pname} removes {_cut(pain.lower(), 70)} through {focus.lower()}."
        cta = "See How It Works"
    elif stage == "Problem Aware":
        hl = win_hl or f"Built to end {_short_phrase(pain, 6).lower()}"
        sub = f"{pname} pairs {_cut(features.lower(), 68)} for {_cut(driver.lower(), 50)}."
        body = f"{focus}. {rebuttal}."
        cta = cta_pick if cta_pick != "Shop Now" else "See The Fix"
    elif stage == "Solution Aware":
        hl = f"{pname}: {_short_phrase(features, 6)}"
        sub = f"Engineered so {_cut(benefit.lower(), 78)}."
        comp_note = exp_note or rebuttal
        body = f"{comp_note}. {focus}."
        cta = "Compare Specs"
    elif stage == "Product Aware":
        hl = win_hl or f"{pname}: {_short_phrase(benefit, 6)}"
        sub = _cut(quote, 96) if quote else f"{trust_sig or benefit}. {features[:54]}."
        body = f"{rebuttal}. {offer or focus}."
        cta = cta_pick or "Shop Now"
    else:  # Most Aware
        price_str = f" ({mats['price']})" if mats["price"] else ""
        phrase = _clean_text(phrases[idx % len(phrases)]) if phrases else (win_hl or mats["positioning"])
        hl = f"{_short_phrase(phrase, 7)}{price_str}"
        sub = f"{pname}: {offer or benefit}. {rebuttal}."
        body = f"{trust_sig or mats['what']}. {focus}."
        cta = cta_pick or "Order Direct"

    return (
        _clean_text_unit(hl, g),
        _clean_text_unit(sub, g),
        _clean_text_unit(body, g),
        _clean_text(cta),
    )


def _normalize_platform(platform: str | None) -> str:
    raw = str(platform or "meta").strip().lower()
    aliases = {
        "": "meta",
        "meta": "meta",
        "facebook": "meta",
        "instagram": "meta",
        "ig": "meta",
        "fb": "meta",
        "google": "google",
        "pmax": "google",
        "google_pmax": "google",
        "youtube": "google",
        "demand_gen": "google",
        "both": "both",
        "all": "both",
        "cross": "both",
    }
    norm = aliases.get(raw)
    if norm not in PLATFORMS:
        raise ValueError(f"Unsupported platform '{platform}'. Choose one of: {', '.join(PLATFORMS)}")
    return norm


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
    platform: str = "meta",
    design_levers: dict | None = None,
) -> tuple[str, str]:
    plat = _normalize_platform(platform)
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
    levers_note = ""
    if isinstance(design_levers, dict) and design_levers:
        lever_bits = [f"{k.replace('_', ' ')}: {v}" for k, v in design_levers.items() if v]
        if lever_bits:
            levers_note = f" Design Levers -> {', '.join(lever_bits)}."
    plat_tag = (
        "Google PMax / Demand Gen Static" if plat == "google"
        else ("Meta + Google Cross-Platform Static" if plat == "both" else "Paid Social Static")
    )
    google_safe_note = (
        " Google PMax & Demand Gen safe-zone: keep the hero product and focal subject centered inside the inner 80% safe zone "
        "for clean 1.91:1 landscape (1200x628), 1:1 square (1200x1200), and 4:5 portrait (960x1200) crops, with clean uncluttered backgrounds and zero edge-clipped badges."
        if plat in ("google", "both") else ""
    )

    nano = _clean_text(
        f"[{layout['aspect_ratio']} {plat_tag} | {brand_name} | {layout['name']} | {stage}] "
        f"{ref_note} Composition: {layout['composition']}{dna_note}{levers_note}{google_safe_note} "
        f"Color Palette: {hex_str}. Typography system: two-tone {head_font} headline container reading \"{headline}\" "
        f"with clean {body_font} subhead \"{subhead}\" and solid pill CTA \"{cta}\". "
        f"Brand rules: {must_str}. Avoid: {ban_str}. Zero em dashes, crisp photoreal product fidelity, no garbled text."
    )
    gpt_img = _clean_text(
        f"Create a high-converting {layout['aspect_ratio']} D2C static advertisement image ({plat_tag}) for {brand_name} featuring {pname}. "
        f"Visual style and layout: {layout['name']} ({layout['composition']}). {ref_note}{dna_note}{levers_note}{google_safe_note} "
        f"Use exact brand hex palette: {hex_str}. "
        f"Place a structured text container in {head_font} with headline '{headline}', subhead '{subhead}', and CTA badge '{cta}'. "
        f"Mandatory rules: {must_str}. Negative constraints: {ban_str}, no distorted logos, no extra fingers, no em dashes."
    )
    return nano, gpt_img


# ------------------------------------------------------------------ AI art direction for static ads
#
# The design model art-directs each static: scene, composition, camera, light, where the words sit, the type and the
# colour use. The brand's design guide, its theme, the product facts, the reference photo and any winning visual DNA
# go in as context; the layout library is only an optional idea. The words on the image are the checked copy, passed
# in verbatim. The prompt is then checked (exact words, no other quoted text, a brand colour, the guide's explicit
# rules), repaired once, and replaced by the fixed template prompt if it still fails. design_source says which.

DESIGN_TASK = "design"
_ART_WORKERS = 4

_ART_DIRECTOR_SYSTEM = """You are a senior art director for paid social and Google display ads. You design one static
ad image for one brand and write the prompt an image model will render.
You have full creative control: the scene, composition, camera and lens, light, mood, where the words sit, the type
treatment and how the brand colours are used. LAYOUT IDEA, when given, is only inspiration; you may ignore it. Do not
fall back on a generic ad template. Design the image that will stop the scroll and sell for this brand and this buyer.

BRAND STYLE is the brand's design guide and theme. Use its colours (name at least one by its hex code), fonts and logo
so the ad is clearly this brand, and follow every rule the guide or BRAND RULES state. Inside those rules the design is
yours.
ON-IMAGE WORDS are fixed and already checked. Put each one in the prompt exactly as given, inside double quotes, and
say where it sits and how it is set. Use double quotes for nothing else. Ask for no other words, numbers, prices,
badges, seals, star ratings or labels on the image. If ON-IMAGE WORDS is empty, the image carries no text at all.
FACTS is the only source for what the product is and looks like. Never show a claim that is not in FACTS: no awards,
certifications, ratings, guarantees, discounts or results.
If a REFERENCE PHOTO is given, the product must match it exactly in shape, colour, finish and label.
Plain words. No em dashes. Return only one JSON object, no prose and no code fences:
{"concept": "<one plain line: the idea of this ad>", "prompt": "<the full image prompt, 80 to 220 words>"}"""

_ART_CHECK_SYSTEM = """You review one image-ad prompt for a brand against the brand's own design guide and rules.
Flag only clear breaks of rules the DESIGN GUIDE or BRAND RULES state: imagery they forbid, fonts they ban, colours
they say never to use (or never to use for text), text-on-colour pairs they call unreadable, and logo misuse they
forbid. Do not flag taste, layout choices or anything the rules do not say.
Return only JSON: {"issues": [{"rule": "<the rule>", "why": "<short>"}]}. Return {"issues": []} when the prompt is fine."""

_QUOTED_RE = re.compile(r"\"([^\"]+)\"|“([^”]+)”|(?<![A-Za-z0-9])'([^'\n]{2,}?)'(?![A-Za-z0-9])")
_ART_CLAIM_RE = re.compile(
    r"\b(star ratings?|\d\s*stars?|five[- ]stars?|5[- ]stars?|award\w*|certif\w*|guarantee\w*|warrant\w*|"
    r"money[- ]back|best[- ]?sell\w*|number one|clinically|dermatologist[- ]tested|free shipping|"
    r"\d+\s*%\s*off)\b|#1\b", re.I)


def _plat_tag(plat: str) -> str:
    if plat == "google":
        return "Google PMax / Demand Gen Static"
    return "Meta + Google Cross-Platform Static" if plat == "both" else "Paid Social Static"


def _google_safe_note(plat: str) -> str:
    if plat not in ("google", "both"):
        return ""
    return ("Google PMax and Demand Gen safe zone: keep the product and the focal subject inside the inner 80% so the "
            "image crops cleanly to 1.91:1 (1200x628), 1:1 (1200x1200) and 4:5 (960x1200), with nothing clipped at "
            "the edges.")


def _norm_words(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _quoted_spans(prompt: str) -> list[str]:
    return [_norm_words(next(g for g in m.groups() if g is not None)) for m in _QUOTED_RE.finditer(prompt or "")]


def _art_prompt_issues(prompt: str, words: list[str], brand_hexes: list[str], facts_blob: str) -> list[dict]:
    """The hard checks: the exact checked words and nothing else in quotes, a brand colour, no invented claim imagery."""
    issues: list[dict] = []
    if not _norm_words(prompt) or len(prompt.split()) < 25:
        return [{"kind": "empty", "quote": "", "why": "The prompt is missing or too short to render."}]
    want = [_norm_words(w) for w in words if _norm_words(w)]
    spans = _quoted_spans(prompt)
    for sp in spans:
        if sp not in want:
            issues.append({"kind": "extra_text", "quote": sp[:80],
                           "why": "This quoted text is not one of the checked on-image words. Remove it."})
    for w in want:
        if w not in spans:
            issues.append({"kind": "missing_text", "quote": w[:80],
                           "why": "This checked on-image text must appear exactly, inside double quotes."})
    if brand_hexes:
        low = prompt.lower()
        if not any(h.lower() in low for h in brand_hexes):
            issues.append({"kind": "colour", "quote": "",
                           "why": "Use at least one brand colour by its hex code: " + ", ".join(brand_hexes[:6]) + "."})
    outside = _QUOTED_RE.sub(" ", prompt)
    facts_low = facts_blob.lower()
    for m in _ART_CLAIM_RE.finditer(outside):
        if m.group(0).lower() not in facts_low:
            issues.append({"kind": "claim", "quote": m.group(0),
                           "why": "This shows a claim the facts do not back. Take it out of the image."})
    return issues


def _art_rule_check(root: Path, prompt: str, style: dict, rules: list[str], checker) -> tuple[list[dict], str | None]:
    guide = (style.get("guide") or "").strip()
    if not guide and not rules:
        return [], None
    body = ("DESIGN GUIDE\n" + (guide[:10000] or "(none on file)") + "\n\nBRAND RULES\n"
            + ("\n".join(f"- {r}" for r in rules) or "(none)") + "\n\nIMAGE PROMPT\n" + prompt[:6000])
    raw, _m, err = ai_writer._call(Path(root), ai_writer.CHECK_TASK, _ART_CHECK_SYSTEM, body, checker, 1200, 180)
    j = ai_writer.parse_json(raw) if raw else None
    if not isinstance(j, dict):
        return [], err or "the design rule check returned nothing"
    out = []
    for it in j.get("issues") or []:
        if isinstance(it, dict) and (it.get("rule") or it.get("why")):
            out.append({"kind": "design_rule", "quote": "",
                        "why": f"{_clean_text(it.get('rule'))[:120]}: {_clean_text(it.get('why'))[:120]}".strip(": ")})
    return out, None


def _art_context(root: Path, ctx: dict, prod: dict, av: dict, grounding: dict, guardrails: dict,
                 logo_url: str = "") -> dict:
    """Shared, read-only context for every art-direction call in one batch."""
    real_palette = {}
    for c in ctx.get("colors") or []:
        hx = str((c or {}).get("hex") or "").strip()
        if re.fullmatch(r"#[0-9a-fA-F]{3,8}", hx):
            real_palette[_clean_text(c.get("name") or c.get("role") or hx) or hx] = hx.upper()
    gl = brand_brain.parse_brand_guidelines(root)
    fonts = {k: v for k, v in (gl.get("typography") or {}).items() if isinstance(v, str)}
    style = ai_design.brand_style(root, palette=real_palette, fonts=fonts, logo_url=logo_url)
    facts, _offer_ok = _creative_facts(ctx, prod, av, grounding)
    rules = [*guardrails.get("banned", []), *guardrails.get("must_use", [])]
    return {
        "style": style,
        "brand_hexes": list(dict.fromkeys(str(v).upper() for v in (style.get("colours") or {}).values())),
        "facts": facts,
        "facts_blob": ai_writer.facts_text(facts),
        "rules": [_clean_text(r) for r in rules if _clean_text(r)][:16],
    }


def _art_brief(job: dict, actx: dict) -> str:
    style = actx["style"]
    style_block = json.dumps({"colours": style.get("colours"), "fonts": style.get("fonts"),
                              "logo_url": style.get("logo_url") or "none"}, ensure_ascii=False)
    words = job["words"]
    word_block = "\n".join(f'- {role}: "{w}"' for role, w in words) if words else "(none: no text on this image)"
    ref = job.get("ref_asset") or {}
    ref_line = (f"{ref.get('path') or ref.get('name')} (product folder: {ref.get('product_folder') or 'unknown'})"
                if ref else "(none: design the product from FACTS)")
    dna = job.get("visual_dna") or {}
    dna_block = (json.dumps({k: dna.get(k) for k in ("source_ad", "layout_grammar", "visual_cues", "why_worked")
                             if dna.get(k)}, ensure_ascii=False) if dna else "(none)")
    levers = {k: v for k, v in (job.get("design_levers") or {}).items() if v}
    layout = job.get("layout") or {}
    safe = _google_safe_note(job["platform"])
    return (
        f"JOB\nArt-direct static ad {job['slot']} of {job['count']} for {actx['facts'].get('brand') or 'the brand'}: "
        f"{job['purpose']}\n\n"
        f"PLATFORM\n{_plat_tag(job['platform'])}. Aspect ratio {job['aspect_ratio']}.{(' ' + safe) if safe else ''}\n\n"
        f"BUYER AND STAGE\nBuyer: {job.get('avatar') or 'core buyer'}. Awareness stage: {job.get('stage') or 'any'}."
        f"{(' What this ad tests: ' + job['mutated']) if job.get('mutated') else ''}\n\n"
        f"ON-IMAGE WORDS (exact, already checked)\n{word_block}\n\n"
        f"FACTS\n{actx['facts_blob']}\n\n"
        f"BRAND STYLE\n{style_block}\n\nDESIGN GUIDE\n{(style.get('guide') or '(none on file)')[:10000]}\n\n"
        f"BRAND RULES\n" + ("\n".join(f"- {r}" for r in actx["rules"]) or "(none)") + "\n\n"
        f"REFERENCE PHOTO\n{ref_line}\n\nWINNING VISUAL DNA (learn from it, do not copy it)\n{dna_block}\n\n"
        f"DESIGN LEVERS\n{json.dumps(levers, ensure_ascii=False) if levers else '(none)'}\n\n"
        f"LAYOUT IDEA (optional, ignore it if you have a better idea)\n"
        f"{layout.get('name') or 'none'}: {layout.get('composition') or ''}"
    )


def _derive_image_prompts(prompt: str, *, brand_name: str, aspect_ratio: str, plat: str, has_words: bool) -> tuple[str, str]:
    """Both prompt outputs from the one AI prompt: the platform tag and safe zone are added, never extra words."""
    safe = _google_safe_note(plat)
    text_rule = ("Render the double-quoted words exactly as written and no other text."
                 if has_words else "No text, letters or numbers anywhere on the image.")
    nano = _clean_text(f"[{aspect_ratio} {_plat_tag(plat)} | {brand_name}] {prompt} {safe} {text_rule}")
    gpt = _clean_text(f"Create a {aspect_ratio} static ad image ({_plat_tag(plat)}) for {brand_name}. {prompt} {safe} "
                      f"{text_rule} No distorted logos, no extra fingers.")
    return nano, gpt


def _art_direct_one(root: Path, job: dict, actx: dict, *, designer, checker) -> dict:
    """One art-direction call, its checks and one repair round. Returns {ok, prompt, concept, model, notes, ...}."""
    words = [w for _r, w in job["words"]]
    brief = _art_brief(job, actx)
    raw, model, err = ai_writer._call(Path(root), DESIGN_TASK, _ART_DIRECTOR_SYSTEM, brief, designer, 1600, 240)
    data = ai_writer.parse_json(raw) if raw else None
    if not isinstance(data, dict) or not _clean_text(data.get("prompt")):
        return {"ok": False, "model": model, "error": err or "the design model gave no prompt"}
    prompt = _clean_text(data.get("prompt"))
    concept = _clean_text(data.get("concept"))
    notes: list[str] = []

    def all_issues(p: str) -> list[dict]:
        hard = _art_prompt_issues(p, words, actx["brand_hexes"], actx["facts_blob"])
        if hard:
            return hard
        rule_issues, rule_err = _art_rule_check(root, p, actx["style"], actx["rules"], checker)
        if rule_err and not any("design guide check" in n for n in notes):
            notes.append(f"The design guide check did not run ({rule_err}).")
        return rule_issues

    issues = all_issues(prompt)
    found = len(issues)
    if issues:
        fix = (brief + "\n\nYOUR LAST PROMPT\n" + prompt + "\n\nFIX THESE POINTS AND KEEP THE REST OF THE DESIGN\n"
               + "\n".join(f"- {i['why']}{(' (' + i['quote'] + ')') if i['quote'] else ''}" for i in issues))
        raw2, model2, err2 = ai_writer._call(Path(root), DESIGN_TASK, _ART_DIRECTOR_SYSTEM, fix, designer, 1600, 240)
        data2 = ai_writer.parse_json(raw2) if raw2 else None
        if not isinstance(data2, dict) or not _clean_text(data2.get("prompt")):
            return {"ok": False, "model": model2 or model, "issues": issues,
                    "error": err2 or "the design model gave no repaired prompt"}
        prompt = _clean_text(data2.get("prompt"))
        concept = _clean_text(data2.get("concept")) or concept
        issues = all_issues(prompt)
        if issues:
            return {"ok": False, "model": model2 or model, "issues": issues,
                    "error": "the prompt still broke a check after one repair: "
                             + "; ".join(i["why"] for i in issues[:3])}
        notes.append(f"The design check found {found} point(s) and the designer fixed them.")
    return {"ok": True, "prompt": prompt, "concept": concept, "model": model, "notes": notes,
            "issues_found": found}


def _art_direct_batch(root: Path, jobs: list[dict], actx: dict, *, designer, checker) -> list[dict]:
    """Art-direct every static in parallel (4 at a time) so a 10 to 50 ad sprint is not one long queue."""
    if not jobs:
        return []
    from concurrent.futures import ThreadPoolExecutor

    def run(job):
        try:
            return _art_direct_one(root, job, actx, designer=designer, checker=checker)
        except Exception as e:
            return {"ok": False, "model": "", "error": str(e)[:200]}

    with ThreadPoolExecutor(max_workers=_ART_WORKERS) as pool:
        return list(pool.map(run, jobs))


def _art_direct_items(root: Path, items: list[dict], jobs: list[dict], *, ctx: dict, prod: dict, av: dict,
                      grounding: dict, guardrails: dict, brand_name: str, plat: str, mode: str, use_ai: bool,
                      designer, checker) -> dict:
    """Run the art direction for a batch, write each item's prompts and label, and return the batch label."""
    if mode == "pdp_factory":
        note = "PDP gallery frames use fixed slot layouts with an HTML text layer, so no AI designer runs here."
        for it in items:
            it["design_notes"] = [note]
        return {"design_source": "template", "design_model": "", "design_notes": [note]}
    why = ""
    if not use_ai:
        why = "AI was switched off for this run"
    elif designer is None and not ai_writer.ai_on():
        why = "AI writing is off on this computer"
    results: list[dict] = []
    if not why and jobs:
        try:
            logo_url = str(brand_brain.sync_assets_index(root).get("logo") or "")
        except Exception:
            logo_url = ""
        actx = _art_context(root, ctx, prod, av, grounding, guardrails, logo_url=logo_url)
        results = _art_direct_batch(root, jobs, actx, designer=designer, checker=checker)
    n_ai, models_used, reasons = 0, [], []
    for i, job in enumerate(jobs):
        it = items[job["item"]]
        res = results[i] if i < len(results) else {"ok": False, "error": why or "no design result"}
        if res.get("ok"):
            nano, gpt = _derive_image_prompts(res["prompt"], brand_name=brand_name, aspect_ratio=job["aspect_ratio"],
                                              plat=plat, has_words=bool(job["words"]))
            it.update({"prompt_nano_banana": nano, "prompt_gpt_image": gpt, "design_source": "ai",
                       "design_model": res.get("model") or "", "design_concept": res.get("concept") or "",
                       "design_notes": list(res.get("notes") or [])})
            n_ai += 1
            if res.get("model"):
                models_used.append(res["model"])
        else:
            reason = _clean_text(res.get("error") or why or "the design model did not answer")
            reasons.append(reason)
            it["design_notes"] = [f"Image prompt from the fixed layout template, not designed by AI ({reason}). "
                                  "Read it before you render."]
    total = len(jobs)
    if n_ai:
        notes = [f"AI art-directed {n_ai} of {total} image prompt(s), checked against the brand's design guide, its "
                 "colours and the checked on-image words."]
        if n_ai < total:
            notes.append(f"{total - n_ai} image prompt(s) use the fixed layout template because the AI prompt failed "
                         f"a check or did not come back ({reasons[0]}).")
        return {"design_source": "ai", "design_model": models_used[0] if models_used else "", "design_notes": notes}
    first = reasons[0] if reasons else (why or "no image prompts in this batch")
    return {"design_source": "template", "design_model": "",
            "design_notes": [f"Image prompts come from the fixed layout template, not designed by AI ({first}). "
                             "Read them before you render."]}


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
    platform: str = "meta",
    design_levers: dict | None = None,
    mutation_axis: str | None = None,
    ai_caller=None,
    checker=None,
    designer=None,
    design_checker=None,
) -> dict:
    """Generate a batch of static ad concepts across workflows with 8 Visual Levers & receipts.

    The ad words are written by the owner's copywriting model and checked against the Brand Brain facts; the
    fact-only template fills in only when no model answers or a line is taken out (copy_source says which).
    The image is art-directed by the design model (design_source says so): it writes each image prompt with the
    brand's design guide, theme, product facts, reference photo and winning visual DNA as context, and the checked
    words verbatim. The prompt is checked, repaired once, and falls back to the fixed layout template if it fails."""
    root = Path(root)
    plat = _normalize_platform(platform)
    plat_specs = list(STATIC_PLATFORM_SPECS[plat])
    norm_mode = str(mode or "static_sprint").strip().lower()
    alias = {
        "sprint": "static_sprint",
        "generate-50": "static_sprint",
        "generate_50": "static_sprint",
        "recreate": "recreate_winner",
        "winner": "recreate_winner",
        "iterate": "iterate_winner",
        "iterate_winners": "iterate_winner",
        "pdp": "pdp_factory",
        "pdp_12": "pdp_factory",
        "photo": "photoshoot",
        "photoshoot_factory": "photoshoot",
    }
    norm_mode = alias.get(norm_mode, norm_mode)
    if norm_mode not in STATIC_MODES:
        raise ValueError(f"Unsupported static mode '{mode}'. Choose one of: {', '.join(STATIC_MODES)}")

    eff_axis = str(mutation_axis or "").strip().lower()
    if eff_axis and eff_axis not in MUTATION_AXES:
        raise ValueError(f"Unsupported mutation_axis '{mutation_axis}'. Choose one of: {', '.join(MUTATION_AXES)}")
    if norm_mode == "iterate_winner" and not eff_axis:
        eff_axis = "hook"

    if count is None:
        if norm_mode in ("pdp_factory", "photoshoot"):
            target_count = 12
        else:
            target_count = 10
    else:
        target_count = max(1, min(50, int(count)))

    ctx = brand_brain.compile_context(root, "creative_static")
    brand_name = _clean_text(ctx.get("brand_name") or Path(root).name)
    palette = _brand_palette(ctx)
    guardrails = _brand_guardrails_split(ctx)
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
    grounding, rag_res = _get_grounding_and_rag(
        root,
        f"static ad {norm_mode} {eff_axis} {prod['name']} {eff_angle}",
        product=prod["name"],
        avatar=av["name"],
    )
    assets = _match_assets_for_product(root, prod["name"])

    batch_id = _new_id("sb")
    now = _now_iso()
    items: list[dict] = []

    winners = _collect_winner_baselines(root, ctx, grounding)
    picked_winner = None
    if winners:
        if reference_id:
            ref_low = str(reference_id).strip().lower()
            picked_winner = next(
                (
                    w for w in winners
                    if ref_low in str(w.get("title") or "").lower()
                    or ref_low in str(w.get("hook") or "").lower()
                    or ref_low in str(w.get("takeaway") or "").lower()
                ),
                winners[0],
            )
        else:
            picked_winner = winners[0]

    avatars_pool = list(ctx.get("avatars") or [av])
    google_ratios = ("1.91:1", "1:1", "4:5")

    # The words on and above each ad: written by AI in one call for the whole batch. PDP gallery frames and photoshoot
    # concepts carry fixed labels, not ad copy, so they skip the writer.
    copy_res: dict | None = None
    ai_ads: dict[int, dict] = {}
    if norm_mode in ("static_sprint", "recreate_winner", "iterate_winner"):
        copy_res = _write_static_copy(
            root,
            ctx=ctx,
            prod=prod,
            av=av,
            grounding=grounding,
            mode=norm_mode,
            axis=eff_axis,
            platform=plat,
            count=target_count,
            angle=eff_angle,
            idea=idea,
            winners=winners,
            picked_winner=picked_winner,
            reference_id=reference_id,
            avatars_pool=avatars_pool,
            use_ai=use_ai,
            ai_caller=ai_caller,
            checker=checker,
        )
        if copy_res.get("ok"):
            for pos, row in enumerate(_ai_rows(copy_res.get("data"), "ads")):
                try:
                    slot_no = int(row.get("slot") or 0)
                except (TypeError, ValueError):
                    slot_no = 0
                key = slot_no if 1 <= slot_no <= target_count and slot_no not in ai_ads else pos + 1
                ai_ads.setdefault(key, row)
    filled_from_template = 0
    art_jobs: list[dict] = []
    mats_cache: dict = {}

    for idx in range(target_count):
        ref_asset = assets[idx % len(assets)] if assets else None
        stage = AWARENESS_STAGES[idx % len(AWARENESS_STAGES)]
        visual_dna = None
        slot_av = avatars_pool[idx % len(avatars_pool)] if (eff_axis == "avatar" and avatars_pool) else av
        slot_levers, mutated_lever_note = _resolve_design_levers(
            design_levers,
            grounding,
            idx,
            mutate_lever=(eff_axis == "visual_lever"),
        )
        baseline_label = prod["name"]
        mutated_var = ""

        if norm_mode in ("recreate_winner", "iterate_winner"):
            win_src = (
                (picked_winner or {})
                if (norm_mode == "iterate_winner" or reference_id or not winners)
                else winners[idx % len(winners)]
            )
            base_layout = STATIC_LAYOUTS[idx % len(STATIC_LAYOUTS)]
            baseline_label = _clean_text(win_src.get("title") or reference_id or "Historical Winner")
            visual_dna = {
                "source_ad": baseline_label,
                "source_format": _clean_text(win_src.get("format") or "Static"),
                "source_hook": _clean_text(win_src.get("hook") or eff_angle or prod.get("positioning_angle") or ""),
                "layout_grammar": _clean_text(win_src.get("visual") or base_layout["composition"]),
                "why_worked": _clean_text(win_src.get("why_worked") or ""),
                "visual_cues": _clean_text(win_src.get("takeaway") or "Lead with concrete detail and crisp headline block"),
                "source": win_src.get("source") or "winning_ads",
            }
            if norm_mode == "iterate_winner" and eff_axis != "visual_lever":
                # Hold baseline visual layout constant across slots during single-variable non-visual mutation
                locked_layout = STATIC_LAYOUTS[0]
                layout = {
                    "id": f"iterate_{eff_axis}_{locked_layout['id']}",
                    "name": f"Iterate ({eff_axis}): {locked_layout['name']}",
                    "aspect_ratio": google_ratios[idx % len(google_ratios)] if plat == "google" else locked_layout["aspect_ratio"],
                    "lever": f"1-Var Mutation: {eff_axis}",
                    "composition": f"{visual_dna['layout_grammar']} held steady while mutating {eff_axis}.",
                }
            else:
                layout = {
                    "id": f"winner_dna_{base_layout['id']}",
                    "name": f"Winner DNA: {base_layout['name']}",
                    "aspect_ratio": google_ratios[idx % len(google_ratios)] if plat == "google" else base_layout["aspect_ratio"],
                    "lever": f"1-Var Mutation: {eff_axis}" if eff_axis else base_layout["lever"],
                    "composition": f"{visual_dna['layout_grammar']} adapted into {base_layout['name']} structure.",
                }
            slot_angle = eff_angle or visual_dna["source_hook"]
            if eff_axis == "angle":
                ang_spec = HEADLINE_ANGLE_TYPES[idx % len(HEADLINE_ANGLE_TYPES)]
                slot_angle = f"{ang_spec['label']}: {eff_angle or prod.get('core_benefit') or visual_dna['source_hook']}"
                mutated_var = f"angle -> {ang_spec['label']}"
            elif eff_axis == "visual_lever":
                mutated_var = f"visual_lever -> {mutated_lever_note}"
            elif eff_axis == "avatar":
                mutated_var = f"avatar -> {slot_av['name']}"
            elif eff_axis == "offer":
                mutated_var = f"offer -> slot {idx + 1}"
            elif eff_axis == "hook":
                mutated_var = f"hook -> {stage}"

            hl, sub, body, cta = _static_copy_for_stage(
                stage,
                prod,
                slot_av,
                slot_angle,
                usps,
                phrases,
                idx,
                grounding=grounding,
                baseline_ad=win_src,
                mutation_axis=eff_axis or None,
                mats_cache=mats_cache,
            )
            # Slot 1 keeps the winner's own hook as the control, except when AI rewrites a winner from scratch.
            if (idx == 0 and visual_dna["source_hook"] and eff_axis not in ("hook", "avatar")
                    and not (ai_ads and norm_mode == "recreate_winner")):
                hl = _clean_text_unit(visual_dna["source_hook"], grounding)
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
            hl = _clean_text_unit(f"{prod['name']}: {slot['type']}"[:56], grounding)
            sub = _clean_text_unit(slot["goal"], grounding)
            body = _clean_text_unit(f"{prod.get('key_features') or prod.get('core_benefit')}. {eff_angle}".strip(". "), grounding)
            cta = "Gallery Frame"
        elif norm_mode == "photoshoot":
            shot = PHOTOSHOOT_CONCEPTS[idx % len(PHOTOSHOOT_CONCEPTS)]
            layout = {
                "id": f"shoot_{idx + 1:02d}_{shot['shot_type']}",
                "name": f"Shoot: {shot['name']}",
                "aspect_ratio": google_ratios[idx % len(google_ratios)] if plat == "google" else ("4:5" if idx % 3 != 2 else "1:1"),
                "lever": f"Photoshoot ({shot['shot_type']})",
                "composition": f"{shot['setting']}. Zero overlay text, pure campaign product photography anchored on real asset.",
            }
            stage = "Product Aware"
            hl = _clean_text_unit(f"{shot['name']} - {prod['name']}", grounding)
            sub = _clean_text_unit(f"Shot type: {shot['shot_type']} | {shot['setting']}", grounding)
            body = _clean_text_unit(f"Reference asset: {ref_asset['path']}" if ref_asset else f"Product spec: {prod.get('what_it_is')}", grounding)
            cta = "Campaign Photo"
        else:
            # static_sprint
            base_layout = STATIC_LAYOUTS[idx % len(STATIC_LAYOUTS)]
            layout = dict(base_layout)
            if plat == "google":
                layout["aspect_ratio"] = google_ratios[idx % len(google_ratios)]
            hl, sub, body, cta = _static_copy_for_stage(
                stage,
                prod,
                slot_av,
                eff_angle,
                usps,
                phrases,
                idx,
                grounding=grounding,
                mats_cache=mats_cache,
            )
            if idea and idx == 0 and idea.get("one_line_hook"):
                sub = _clean_text_unit(idea["one_line_hook"], grounding)

        item_copy_source = "template"
        ai_ad = ai_ads.get(idx + 1)
        if ai_ad:
            control_slot = (norm_mode == "iterate_winner" and idx == 0 and visual_dna
                            and visual_dna.get("source_hook") and eff_axis not in ("hook", "avatar"))
            got = {k: _clean_text(ai_ad.get(k)) for k in ("headline", "subhead", "body", "cta")}
            if got["headline"] or control_slot:
                item_copy_source = "ai"
                if got["headline"] and not control_slot:
                    hl = got["headline"]
                sub = got["subhead"] or sub
                body = got["body"] or body
                cta = got["cta"] if got["cta"] and _is_button_label(got["cta"]) else cta
                if not all(got[k] for k in ("subhead", "body", "cta")):
                    filled_from_template += 1
        elif norm_mode in ("static_sprint", "recreate_winner", "iterate_winner") and (copy_res or {}).get("ok"):
            filled_from_template += 1

        [hl, sub, body, cta], receipt = _clean_and_receipt(
            [hl, sub, body, cta],
            grounding,
            rag_res,
            baseline_used=baseline_label,
        )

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
            platform=plat,
            design_levers=slot_levers,
        )

        item_id = _new_id("st")
        items.append(_clean_obj({
            "id": item_id,
            "batch_id": batch_id,
            "slot_number": idx + 1,
            "mode": norm_mode,
            "mutation_axis": eff_axis or None,
            "mutated_variable": mutated_var or None,
            "baseline_ad": baseline_label,
            "platform": plat,
            "platform_specs": plat_specs,
            "awareness_stage": stage,
            "layout_id": layout["id"],
            "layout_type": layout["name"],
            "scroll_stop_lever": layout["lever"],
            "aspect_ratio": layout["aspect_ratio"],
            "product": prod["name"],
            "avatar": slot_av["name"],
            "angle": eff_angle or prod.get("positioning_angle") or "Core benefit",
            "headline": hl,
            "subhead": sub,
            "body_copy": body,
            "cta": cta,
            "copy_source": item_copy_source,
            "design_levers": slot_levers,
            "colors": palette,
            "guardrails_applied": guardrails,
            "reference_asset": ref_asset,
            "visual_dna": visual_dna,
            "grounding_receipt": receipt,
            "prompt_nano_banana": nano_p,
            "prompt_gpt_image": gpt_p,
            "design_source": "template",
            "design_model": "",
            "design_concept": "",
            "design_notes": [],
            "brain_hash": ctx["brain_hash"],
            "render_status": "prompt_ready",
            "rendered_image_path": None,
            "rendered_image_url": None,
            "render_provider": None,
            "sent_to_launch": False,
            "launch_handoff_id": None,
            "created_at": now,
        }))
        if norm_mode != "pdp_factory":
            on_image = ([] if norm_mode == "photoshoot" else
                        [(role, _clean_text(w).strip('"\u201c\u201d ')) for role, w in
                         (("headline", hl), ("subhead", sub), ("cta", cta)) if _clean_text(w).strip('"\u201c\u201d ')])
            art_jobs.append({
                "item": len(items) - 1,
                "slot": idx + 1,
                "count": target_count,
                "platform": plat,
                "aspect_ratio": layout["aspect_ratio"],
                "stage": stage,
                "avatar": slot_av["name"],
                "mutated": mutated_var,
                "purpose": (f"a campaign product photograph with no text ({layout['composition']})"
                            if norm_mode == "photoshoot" else
                            f"a {stage} ad for {prod['name']}" + (f", angle: {eff_angle}" if eff_angle else "")),
                "words": list(dict.fromkeys(on_image)),
                "ref_asset": ref_asset,
                "visual_dna": visual_dna,
                "design_levers": slot_levers,
                "layout": layout,
            })

    # The image: the design model art-directs every static except PDP gallery frames (fixed slot layouts).
    design_label = _art_direct_items(
        root, items, art_jobs, ctx=ctx, prod=prod, av=av, grounding=grounding, guardrails=guardrails,
        brand_name=brand_name, plat=plat, mode=norm_mode, use_ai=use_ai, designer=designer,
        checker=design_checker if design_checker is not None else checker,
    )

    batch_receipt = items[0]["grounding_receipt"] if items else {
        "score": 100,
        "passed": True,
        "violations": [],
        "grounding_hits": [],
        "truth_sources": _collect_truth_sources(grounding, rag_res),
        "baseline_used": prod["name"],
        "rag_cards": [str(c.get("id") or "") for c in (rag_res or {}).get("cards") or [] if c.get("id")],
    }
    if copy_res is not None:
        copy_label = _copy_label(
            copy_res,
            [f"{filled_from_template} ad(s) have a line from the fact-only template because the AI line was taken out "
             "or missing." if filled_from_template and ai_ads else ""],
            used_ai=bool(ai_ads),
        )
    else:
        copy_label = {"copy_source": "template", "copy_model": "", "brand_check": None,
                      "copy_notes": ["PDP gallery frames and photoshoot concepts use fixed frame and shot names, not "
                                     "ad copy, so no AI writer runs here."]}
    batch = _clean_obj({
        **copy_label,
        **design_label,
        "id": batch_id,
        "mode": norm_mode,
        "mutation_axis": eff_axis or None,
        "platform": plat,
        "platform_specs": plat_specs,
        "count": len(items),
        "product": prod["name"],
        "avatar": av["name"],
        "angle": eff_angle,
        "reference_id": reference_id,
        "design_levers": design_levers or {},
        "idea_id": idea.get("id") if idea else None,
        "brain_hash": ctx["brain_hash"],
        "grounding_receipt": batch_receipt,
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
        "platform": plat,
        "platform_specs": plat_specs,
        "brain_hash": ctx["brain_hash"],
        "grounding_receipt": batch_receipt,
        **copy_label,
        **design_label,
    }


def _write_static_copy(
    root: Path,
    *,
    ctx: dict,
    prod: dict,
    av: dict,
    grounding: dict,
    mode: str,
    axis: str,
    platform: str,
    count: int,
    angle: str,
    idea: dict,
    winners: list[dict],
    picked_winner: dict | None,
    reference_id: str | None,
    avatars_pool: list[dict],
    use_ai: bool,
    ai_caller=None,
    checker=None,
) -> dict:
    """AI writes every slot of a static batch in one call. The slot plan (buyer stage, buyer, angle type, winner to
    learn from) mirrors the loop in generate_static_batch so each answer lands on its slot."""
    plat_label = {"google": "Google Performance Max and Demand Gen", "both": "Meta and Google"}.get(platform, "Meta (Facebook and Instagram)")
    axis_plain = {
        "hook": "the hook (the headline and first line)",
        "visual_lever": "the picture only; keep the words close to the winner",
        "avatar": "the buyer each ad speaks to",
        "angle": "the angle (the reason to buy each ad leads with)",
        "offer": "the offer or reason to act now; use only approved offers from FACTS, or a non-price reason",
    }.get(axis, "")
    slot_lines: list[str] = []
    for idx in range(count):
        stage = AWARENESS_STAGES[idx % len(AWARENESS_STAGES)]
        bits = [f"{idx + 1}. buyer stage: {stage} ({_AUDIT_STAGE_PLAIN.get(stage, '')})"]
        if axis == "avatar" and avatars_pool:
            bits.append(f"buyer: {_clean_text(avatars_pool[idx % len(avatars_pool)].get('name'))}")
        if axis == "angle":
            spec = HEADLINE_ANGLE_TYPES[idx % len(HEADLINE_ANGLE_TYPES)]
            bits.append(f"angle type: {spec['label']} ({spec['role']})")
        if mode == "recreate_winner" and winners and not reference_id:
            w = winners[idx % len(winners)]
            bits.append(f"past winner to learn from: \"{_clean_text(w.get('hook') or w.get('title'))}\" "
                        f"(why it worked: {_clean_text(w.get('why_worked') or 'not recorded')})")
        slot_lines.append("; ".join(bits))
    win = picked_winner or {}
    brief_parts = [
        f"Write {count} static image ads for {plat_label} for the product {_clean_text(prod.get('name'))}.",
        "Each ad has: headline (big text on the image, max 8 words), subhead (smaller text on the image, max 16 "
        "words), body (the primary text above the image, 1 to 3 short sentences) and cta (button text, 1 to 4 words).",
        "Every ad must be a different idea that a buyer at that stage would stop for. Pick the angle yourself.",
        f"The owner's angle: {angle}." if angle else "",
        (f"Media buyer idea to build on: {_clean_text(idea.get('title'))}. Hook: {_clean_text(idea.get('one_line_hook'))}. "
         f"Angle: {_clean_text(idea.get('angle'))}.") if idea else "",
        ("These slots remake the brand's past winning ads. Learn from why each one worked and write new words; do not "
         "copy their lines.") if mode == "recreate_winner" and not (reference_id and win) else "",
        (f"Past winning ad to remake: \"{_clean_text(win.get('hook') or win.get('title'))}\" (why it worked: "
         f"{_clean_text(win.get('why_worked') or 'not recorded')}). Write new words; do not copy its lines.")
        if mode == "recreate_winner" and reference_id and win else "",
        (f"One past winning ad is being tested: \"{_clean_text(win.get('hook') or win.get('title'))}\" (why it worked: "
         f"{_clean_text(win.get('why_worked') or 'not recorded')}). Change only {axis_plain} from slot to slot and keep "
         "the rest close to the winner, so the test reads cleanly.") if mode == "iterate_winner" and win else "",
        "SLOTS",
        *slot_lines,
    ]
    schema = ('{"ads": [{"slot": 1, "headline": "max 8 words", "subhead": "max 16 words", '
              '"body": "1 to 3 short sentences", "cta": "1 to 4 words"}]}  (one object per slot, in slot order)')
    return _write_creative_copy(
        root,
        job="static image ads",
        brief="\n".join(p for p in brief_parts if p),
        schema=schema,
        ctx=ctx,
        prod=prod,
        av=av,
        grounding=grounding,
        use_ai=use_ai,
        ai_caller=ai_caller,
        checker=checker,
        max_tokens=min(12000, 1500 + 260 * count),
    )


def generate_headline_angles(
    root: Path,
    *,
    product: str | None = None,
    avatar: str | None = None,
    angle: str = "",
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
) -> dict:
    """Generate 5 distinct headline angles. AI writes them; the Brand Brain checks them; the template is the fallback."""
    root = Path(root)
    ctx = brand_brain.compile_context(root, "creative_static")
    prod = _pick_product(ctx, product)
    av = _pick_avatar(ctx, avatar)
    grounding, rag_res = _get_grounding_and_rag(
        root,
        f"5 headline angles {prod['name']} {angle}",
        product=prod["name"],
        avatar=av["name"],
    )
    mats = _grounding_materials(grounding, prod, av, angle)
    pname = mats["pname"]
    pain = mats["pains"][0]
    quote = mats["quotes"][0] if mats["quotes"] else ""
    rebuttal = mats["rebuttals"][0]
    win_hl = mats["win_headlines"][0] if mats["win_headlines"] else ""
    offer = mats["offers"][0] if mats["offers"] else ""
    trust = mats["trust"][0] if mats["trust"] else ""
    exp_note = mats["exp_notes"][0] if mats["exp_notes"] else ""
    focus_note = f" ({mats['focus']})" if angle else ""

    raw_specs = [
        (
            "Problem-First",
            f"End {_short_phrase(pain, 7).lower()} before it ruins another day",
            f"{pname} fixes {pain.lower()} with {_cut(mats['features'].lower(), 70)}.",
            f"Grounded in {mats['avatar_name']} primary pain point.",
            mats["ctas"][0],
        ),
        (
            "Specific Proof",
            win_hl or (_cut(quote, 72) if quote else f"{pname}: {_short_phrase(mats['features'], 7)}"),
            f"{exp_note or trust or quote or mats['benefit']}{focus_note}.",
            "Grounded in verified customer quotes and winning historical ads.",
            mats["ctas"][1 % len(mats["ctas"])],
        ),
        (
            "Objection Flip",
            f"Still wondering if {pname} holds up? Check {_cut(rebuttal.lower(), 46)}",
            f"{rebuttal}. {offer or mats['features']}.",
            "Turns top buyer hesitation directly into the primary proof point.",
            "See Proof",
        ),
        (
            "Identity Callout",
            f"For {mats['avatar_name'].replace('The ', '')}s who refuse {_short_phrase(pain, 5).lower()}",
            f"Engineered for {mats['driver'].lower()} with {_cut(mats['features'].lower(), 65)}.",
            f"Speaks directly to {mats['avatar_name']} identity and standards.",
            mats["ctas"][2 % len(mats["ctas"])],
        ),
        (
            "Direct Benefit",
            f"{pname}: {_short_phrase(mats['benefit'], 8)}" + (f" ({mats['price']})" if mats["price"] else ""),
            f"{mats['positioning']}. {offer or trust or rebuttal}.",
            "Plain-spoken product outcome paired with direct storefront offer.",
            mats["ctas"][-1],
        ),
    ]

    brief = "\n".join(p for p in [
        f"Write 5 ad headlines for {_clean_text(prod.get('name'))}, one for each angle type below, each with a subhead, "
        "a one-line reason it works, and button text.",
        f"The owner's focus: {angle}." if angle else "",
        "ANGLE TYPES",
        *[f"- {m['id']}: {m['label']}. {m['role']}" for m in HEADLINE_ANGLE_TYPES],
        "Headline max 10 words. Subhead max 20 words. Button text 1 to 4 words.",
    ] if p)
    schema = ('{"angles": [{"id": "angle type id from the list", "headline": "...", "subhead": "...", '
              '"why_it_works": "one plain sentence", "cta": "1 to 4 words"}]}  (5 objects, one per angle type)')
    copy_res = _write_creative_copy(
        root, job="ad headline angles", brief=brief, schema=schema, ctx=ctx, prod=prod, av=av, grounding=grounding,
        use_ai=use_ai, ai_caller=ai_caller, checker=checker,
    )
    ai_by_id: dict[str, dict] = {}
    if copy_res.get("ok"):
        rows = _ai_rows(copy_res.get("data"), "angles")
        ids = [m["id"] for m in HEADLINE_ANGLE_TYPES]
        for pos, row in enumerate(rows):
            rid = str(row.get("id") or "").strip().lower()
            key = rid if rid in ids and rid not in ai_by_id else (ids[pos] if pos < len(ids) else "")
            if key and key not in ai_by_id:
                ai_by_id[key] = row

    angles_out: list[dict] = []
    all_lines: list[str] = []
    for meta, (ang_label, hl_raw, sub_raw, why_raw, cta_raw) in zip(HEADLINE_ANGLE_TYPES, raw_specs):
        item_source = "template"
        row = ai_by_id.get(meta["id"])
        if row and _clean_text(row.get("headline")):
            item_source = "ai"
            hl_raw = _clean_text(row.get("headline"))
            sub_raw = _clean_text(row.get("subhead")) or sub_raw
            why_raw = _clean_text(row.get("why_it_works")) or why_raw
            cta_new = _clean_text(row.get("cta"))
            cta_raw = cta_new if cta_new and _is_button_label(cta_new) else cta_raw
        [hl_c, sub_c, why_c, cta_c], item_rcpt = _clean_and_receipt(
            [hl_raw, sub_raw, why_raw, cta_raw],
            grounding,
            rag_res,
            baseline_used=win_hl or prod["name"],
        )
        all_lines.extend([hl_c, sub_c])
        angles_out.append(_clean_obj({
            "id": meta["id"],
            "angle_type": ang_label,
            "role": meta["role"],
            "headline": hl_c,
            "subhead": sub_c,
            "why_it_works": why_c,
            "cta": cta_c,
            "copy_source": item_source,
            "grounding_receipt": item_rcpt,
        }))

    _, pack_receipt = _clean_and_receipt(
        all_lines,
        grounding,
        rag_res,
        baseline_used=win_hl or prod["name"],
    )
    n_template = sum(1 for a in angles_out if a["copy_source"] == "template")
    payload = _clean_obj({
        "ok": True,
        **_copy_label(copy_res, [f"{n_template} of 5 angles came from the fact-only template because the AI line was "
                                 "taken out or missing." if ai_by_id and n_template else ""], used_ai=bool(ai_by_id)),
        "brand_name": mats["brand_name"],
        "product": pname,
        "avatar": av["name"],
        "angle_focus": mats["focus"],
        "headlines": angles_out,
        "angles": angles_out,
        "grounding_receipt": pack_receipt,
        "created_at": _now_iso(),
    })
    _write_json(_desk_dir(root) / "headline_angles.json", payload)
    return payload


# ================================================================== STRATEGIC CREATIVE AUDIT

_AUDIT_STOPWORDS = frozenset({
    "about", "after", "again", "also", "back", "been", "before", "being", "best", "both", "cant", "come", "could",
    "does", "doesnt", "done", "dont", "each", "even", "every", "from", "gets", "give", "have", "here", "into",
    "just", "keep", "know", "like", "look", "made", "make", "many", "more", "most", "much", "need", "only", "other",
    "over", "really", "same", "should", "some", "such", "take", "than", "that", "their", "them", "then", "there",
    "these", "they", "thing", "this", "those", "through", "very", "want", "well", "were", "what", "when", "where",
    "which", "while", "will", "with", "without", "would", "your", "yours", "youre", "still", "shop", "today",
})
_AUDIT_OFFER_RE = re.compile(
    r"(\d+\s?%\s?off|\bflat\s+\S+\s+off\b|\bsale\b|\bdiscount\w*|\bcoupon\b|\bpromo\b|\buse code\b|\bcode\s+[A-Z0-9]{3,}"
    r"|\bfree (?:shipping|delivery|gift)\b|\boffer\b|\bdeal\b|\bbogo\b|\bbuy \d|\u20b9\s?\d|\brs\.?\s?\d|\$\s?\d)",
    re.I,
)
_AUDIT_COMPARE_RE = re.compile(r"\b(vs\.?|versus|unlike|compared|instead of|better than|alternatives?|switch(?:ed|ing)? (?:to|from))\b", re.I)
_AUDIT_MECHANISM_RE = re.compile(r"\b(how it works|made with|built with|made from|designed to|engineered|formula|mechanism|because it)\b", re.I)
_AUDIT_PROOF_RE = re.compile(r"\b(reviews?|rated|stars?|customers|bestsell\w*|best-sell\w*|loved by|verified|ratings?)\b", re.I)
_AUDIT_PROBLEM_RE = re.compile(r"\b(tired of|no more|stop|struggl\w*|problem|hate|worried|annoy\w*|never again|sick of|fed up|ruin\w*)\b", re.I)
_AUDIT_CURIOSITY_RE = re.compile(r"^(why|the secret|nobody|no one|here'?s why|this is why|the reason|what (?:nobody|no one)|the truth)\b", re.I)
_AUDIT_VOICE_RE = re.compile(r"^(?:[\"'\u201c\u2018]|i\b|i'm\b|i've\b|my\b|we\b|we're\b)", re.I)

_AUDIT_STAGE_PLAIN: dict[str, str] = {
    "Unaware": "people who do not know they have the problem yet",
    "Problem Aware": "people who feel the problem but do not know a fix",
    "Solution Aware": "people comparing fixes who have not looked at your product",
    "Product Aware": "people who know your product but have not bought",
    "Most Aware": "people ready to buy who are waiting for the right offer",
}

_AUDIT_DIM_HELP: dict[str, str] = {
    "personas": "The buyer types in your brand files. An ad counts for a buyer when its words match that buyer's pains, hooks or quotes.",
    "desires": "What each buyer wants most, from your brand files. An ad counts when its words match that want.",
    "awareness": "How much the buyer already knows. Offers speak to ready buyers; reviews to people who know you; comparisons to people weighing fixes; pains to people who feel the problem; stories to everyone else.",
    "hook_types": "How the first line opens: a question, a pain, a number, a customer's words, a puzzle, an offer, a comparison or a plain statement.",
    "formats": "Still image, video, carousel or catalog ad, from your ad library and ad copy files.",
}

_AUDIT_DIM_LABELS: dict[str, str] = {
    "personas": "Buyers",
    "desires": "Buyer wants",
    "awareness": "Buyer stage",
    "hook_types": "Hook type",
    "formats": "Format",
}


def _audit_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z']{3,}", str(text or "").lower()) if w.replace("'", "") not in _AUDIT_STOPWORDS}


def _audit_float(val) -> float | None:
    try:
        f = float(str(val).strip())
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _audit_read_csv(path: Path, limit: int) -> list[dict]:
    if not Path(path).is_file():
        return []
    rows: list[dict] = []
    try:
        with Path(path).open(encoding="utf-8", errors="replace", newline="") as fh:
            for i, row in enumerate(csv.DictReader(fh)):
                if i >= limit:
                    break
                rows.append(row)
    except (OSError, csv.Error):
        return []
    return rows


def _audit_format(*raw) -> str:
    s = " ".join(str(x or "") for x in raw).lower()
    if not s.strip():
        return ""
    if re.search(r"dpa|catalog|catalogue|product_set", s):
        return "Catalog ad"
    if "carousel" in s:
        return "Carousel"
    if re.search(r"video|reel|mp4|ugc", s):
        return "Video"
    if re.search(r"image|static|photo|single|picture|jpe?g|png", s):
        return "Static image"
    return ""


def _audit_hook_type(hook: str, pain_tokens: set[str]) -> str:
    s = _clean_text(hook)
    if not s:
        return ""
    if _AUDIT_OFFER_RE.search(s):
        return "Offer"
    if "?" in s:
        return "Question"
    if _AUDIT_VOICE_RE.match(s):
        return "Customer voice"
    if _AUDIT_COMPARE_RE.search(s):
        return "Comparison"
    if re.search(r"\d", s):
        return "Proof or number"
    if _AUDIT_CURIOSITY_RE.match(s):
        return "Curiosity"
    if _AUDIT_PROBLEM_RE.search(s) or (pain_tokens and len(_audit_tokens(s) & pain_tokens) >= 2):
        return "Problem callout"
    return "Bold statement"


def _audit_awareness(text: str, brand_tokens: set[str], pain_tokens: set[str]) -> str:
    s = _clean_text(text)
    if not s:
        return ""
    if _AUDIT_OFFER_RE.search(s):
        return "Most Aware"
    if _AUDIT_PROOF_RE.search(s):
        return "Product Aware"
    if _AUDIT_COMPARE_RE.search(s) or _AUDIT_MECHANISM_RE.search(s):
        return "Solution Aware"
    toks = _audit_tokens(s)
    if _AUDIT_PROBLEM_RE.search(s) or (pain_tokens and len(toks & pain_tokens) >= 2):
        return "Problem Aware"
    if brand_tokens and toks & brand_tokens:
        return "Product Aware"
    return "Unaware"


def _audit_best_match(toks: set[str], options: list[tuple[str, set[str]]]) -> str:
    best, best_n, tie = "", 0, False
    for label, otoks in options:
        n = len(toks & otoks)
        if n > best_n:
            best, best_n, tie = label, n, False
        elif n == best_n and n > 0:
            tie = True
    return "" if (best_n == 0 or tie) else best


def _audit_norm_entropy(counts: list[int], k: int) -> float | None:
    n = sum(c for c in counts if c > 0)
    kk = min(int(k), n)
    if n < 2 or kk < 2:
        return None
    h_val = -sum((c / n) * math.log(c / n) for c in counts if c > 0)
    return max(0.0, min(1.0, h_val / math.log(kk)))


def _audit_collect_records(root: Path, ctx: dict, brand_tokens: set[str]) -> tuple[list[dict], list[dict]]:
    """Gather every ad the brand ran (and every desk draft) from its own files only. Returns (records, sources)."""
    root = Path(root)
    records: dict[str, dict] = {}

    def _key(ad_id: str, headline: str, body: str) -> str:
        if ad_id:
            return f"id:{ad_id}"
        return "tx:" + re.sub(r"\s+", " ", f"{headline}|{body[:80]}".lower()).strip()

    def _upsert(rec: dict) -> None:
        k = _key(rec.get("ad_id") or "", rec.get("headline") or "", rec.get("body") or "")
        if k in ("tx:|", "tx:"):
            return
        cur = records.get(k)
        if cur is None:
            records[k] = rec
            return
        for fld, val in rec.items():
            if val in (None, "", 0, 0.0) or fld == "source":
                continue
            if cur.get(fld) in (None, "", 0, 0.0):
                cur[fld] = val
        if rec.get("source") and rec["source"] not in cur.setdefault("sources", [cur.get("source")]):
            cur["sources"].append(rec["source"])

    counts = {"ad_copy_repo": 0, "warehouse": 0, "winning_ads": 0, "library": 0, "library_copy": 0, "drafts": 0}

    repo = _read_json(root / "playbooks" / "ad_copy_repo.json", {})
    for ad in (repo.get("items") if isinstance(repo, dict) else []) or []:
        if not isinstance(ad, dict):
            continue
        counts["ad_copy_repo"] += 1
        _upsert({
            "ad_id": str(ad.get("ad_id") or ""),
            "name": _clean_text(ad.get("ad_name") or ad.get("headline") or ""),
            "headline": _clean_text(ad.get("headline") or ""),
            "body": _clean_text(ad.get("primary_text") or ""),
            "format": _audit_format(ad.get("format")),
            "spend": _audit_float(ad.get("spend")) or 0.0,
            "roas": _audit_float(ad.get("roas")),
            "in_market": True,
            "source": "ad_copy_repo",
        })

    for ad in brand_grounding._read_duckdb_ad_copy(root, limit=200):
        counts["warehouse"] += 1
        _upsert({
            "ad_id": str(ad.get("ad_id") or ""),
            "name": _clean_text(ad.get("ad_name") or ""),
            "headline": _clean_text(ad.get("headline") or ""),
            "body": _clean_text(ad.get("primary_text") or ""),
            "format": _audit_format(ad.get("format")),
            "spend": _audit_float(ad.get("spend")) or 0.0,
            "roas": _audit_float(ad.get("roas")),
            "in_market": True,
            "source": "warehouse",
        })

    for w in (ctx.get("winning_ads") or {}).get("ads") or []:
        if not isinstance(w, dict):
            continue
        counts["winning_ads"] += 1
        _upsert({
            "ad_id": "",
            "name": _clean_text(w.get("title") or ""),
            "headline": _clean_text(w.get("hook") or w.get("headline") or ""),
            "body": "",
            "format": _audit_format(w.get("format")),
            "spend": 0.0,
            "roas": None,
            "in_market": True,
            "source": "winning_ads",
        })

    lib = root / "creative_library"
    copy_by_id: dict[str, dict] = {}
    for row in _audit_read_csv(lib / "copy" / "meta_ad_copies.csv", 3000):
        ad_id = str(row.get("ad_id") or "").strip()
        if not ad_id:
            continue
        cur = copy_by_id.setdefault(ad_id, {"title": "", "body": "", "format": ""})
        if not cur["title"] and row.get("title"):
            cur["title"] = _clean_text(row["title"])
        if not cur["body"] and row.get("body"):
            cur["body"] = _clean_text(row["body"])
        if not cur["format"] and row.get("format"):
            cur["format"] = row["format"]
    counts["library_copy"] = len(copy_by_id)

    seen_lib: set[str] = set()
    for row in _audit_read_csv(lib / "manifest.csv", 1500):
        ad_id = str(row.get("ad_id") or "").strip()
        if not ad_id:
            continue
        seen_lib.add(ad_id)
        cp = copy_by_id.get(ad_id) or {}
        counts["library"] += 1
        _upsert({
            "ad_id": ad_id,
            "name": _clean_text(row.get("ad_name") or ""),
            "headline": cp.get("title") or "",
            "body": cp.get("body") or "",
            "format": _audit_format(row.get("media_type"), row.get("format_detail")) or _audit_format(cp.get("format")),
            "spend": _audit_float(row.get("spend")) or 0.0,
            "roas": _audit_float(row.get("roas")),
            "hook_rate": _audit_float(row.get("hook_rate_3s")),
            "hold_rate": _audit_float(row.get("hold_rate_3s")),
            "in_market": True,
            "source": "library",
        })
    for ad_id, cp in copy_by_id.items():
        if ad_id in seen_lib:
            continue
        _upsert({
            "ad_id": ad_id,
            "name": "",
            "headline": cp.get("title") or "",
            "body": cp.get("body") or "",
            "format": _audit_format(cp.get("format")),
            "spend": 0.0,
            "roas": None,
            "in_market": True,
            "source": "library_copy",
        })

    # Desk drafts (not yet in market)
    for it in (_load_static_state(root).get("items") or [])[:250]:
        if not isinstance(it, dict):
            continue
        counts["drafts"] += 1
        _upsert({
            "ad_id": f"draft:{it.get('id')}",
            "name": _clean_text(it.get("layout_type") or ""),
            "headline": _clean_text(it.get("headline") or ""),
            "body": _clean_text(f"{it.get('subhead') or ''} {it.get('body_copy') or ''}"),
            "format": "Static image",
            "awareness": it.get("awareness_stage") if it.get("awareness_stage") in AWARENESS_STAGES else "",
            "persona_hint": _clean_text(it.get("avatar") or ""),
            "in_market": False,
            "source": "desk_static",
        })
    for summ in list_video_projects(root)[:40]:
        try:
            proj = _read_json(_video_project_path(root, str(summ.get("id") or "")), {})
        except ValueError:
            proj = {}
        s1 = ((proj or {}).get("stages") or {}).get("script") or {}
        outline = s1.get("beat_outline") or {}
        counts["drafts"] += 1
        _upsert({
            "ad_id": f"draft:{summ.get('id')}",
            "name": _clean_text(summ.get("title") or ""),
            "headline": _clean_text(outline.get("Hook") or ""),
            "body": _clean_text(" ".join(str(outline.get(k) or "") for k in ("Setup", "Demo", "Turn", "CTA"))),
            "format": "Video",
            "persona_hint": _clean_text((((proj or {}).get("stages") or {}).get("avatar") or {}).get("selected_avatar", {}).get("name") or ""),
            "in_market": False,
            "source": "desk_video",
        })

    sources = [
        {"key": "ad_copy_repo", "label": "Past ad copy file", "count": counts["ad_copy_repo"]},
        {"key": "warehouse", "label": "Ads in your Meta data", "count": counts["warehouse"]},
        {"key": "winning_ads", "label": "Winning ads list", "count": counts["winning_ads"]},
        {"key": "library", "label": "Ad library (spend, hook and hold)", "count": counts["library"]},
        {"key": "library_copy", "label": "Ad library copy", "count": counts["library_copy"]},
        {"key": "drafts", "label": "Drafts made on this desk", "count": counts["drafts"]},
    ]
    return list(records.values()), sources


def _audit_strip_quote(text: str) -> str:
    """Drop the reviewer credit and wrapping quote marks from a brand quote."""
    s = _clean_text(text)
    s = re.sub(r"\s*\([^)]{1,60}\)\s*[\"'\u201d]?\s*$", "", s)
    return s.strip(" \"'\u201c\u201d\u2018\u2019")


def _audit_example_for_hook(hook_type: str, mats: dict) -> str:
    """One example opening line per hook type, built only from the brand's own words (never invents a number or offer)."""
    pname = mats["pname"]
    pain = _short_phrase(mats["pains"][0], 10) if mats["pains"] else ""
    quote = _audit_strip_quote(mats["quotes"][0]) if mats["quotes"] else ""
    if hook_type == "Question":
        return f"Still dealing with {pain.lower()}?" if pain else ""
    if hook_type == "Problem callout":
        return f"{pain}. There is a simpler fix." if pain else ""
    if hook_type == "Proof or number":
        for cand in [*mats["usps"], *mats["quotes"], *mats["trust"], mats["features"]]:
            if re.search(r"\d", str(cand or "")):
                return _short_phrase(cand, 14)
        return ""
    if hook_type == "Customer voice":
        return f"\"{_short_phrase(quote, 18)}\"" if quote else ""
    if hook_type == "Curiosity":
        return f"Why {pain.lower()} keeps happening" if pain else ""
    if hook_type == "Offer":
        return mats["offers"][0] if mats["offers"] else ""
    if hook_type == "Comparison":
        return f"{pname} vs the usual pick: {_short_phrase(mats['features'], 8)}"
    if hook_type == "Bold statement":
        return mats["phrases"][0] if mats["phrases"] else mats["positioning"]
    return ""


def run_strategic_creative_audit(root: Path, *, product: str | None = None) -> dict:
    """Gap audit of the brand's creative mix (buyer wants, buyer stages, hook types, buyers, formats),
    a Hook x Hold read on past videos, and an Andromeda diversity score.

    Built only from the brand's own files (Brand Brain, ad copy, ad library, Meta data, desk drafts).
    Deterministic, no network, no AI call. Every number is a count or a ratio of the brand's own data.
    Writes outputs/creative_desk/strategic_audit.json.
    """
    root = Path(root)
    ctx = brand_brain.compile_context(root, "creative_static")
    prod = _pick_product(ctx, product)
    av_default = _pick_avatar(ctx, None)
    grounding, rag_res = _get_grounding_and_rag(
        root,
        f"creative strategy audit gaps hooks formats awareness {prod['name']}",
        product=prod["name"],
    )
    mats = _grounding_materials(grounding, prod, av_default)
    brand_name = _clean_text(ctx.get("brand_name") or root.name)

    brand_tokens = _audit_tokens(brand_name)
    for p in ((ctx.get("products") or {}).get("catalog") or []):
        brand_tokens |= _audit_tokens(p.get("name") or "")
    brand_tokens |= _audit_tokens(prod.get("name") or "")

    ctx_avatars = [a for a in (ctx.get("avatars") or []) if isinstance(a, dict) and a.get("name")]
    pain_tokens: set[str] = set()
    for a in ctx_avatars:
        for pp in a.get("pain_points") or []:
            pain_tokens |= _audit_tokens(pp)
    pain_tokens -= brand_tokens

    # Buyers (personas) and their wants (desires), from the brand's files only
    analysis = _read_json(root / "playbooks" / "creative_analysis.json", {})
    syn = (analysis.get("synthesis") if isinstance(analysis, dict) else None) or {}
    syn_is_real = bool(syn.get("ai"))  # the offline fallback avatars are templates, not the brand's data
    persona_opts: list[tuple[str, set[str]]] = []
    desire_opts: list[tuple[str, set[str]]] = []
    seen_p: set[str] = set()
    seen_d: set[str] = set()

    def _add_desire(text: str) -> None:
        lab = _short_phrase(text, 9)
        if lab and lab.lower() not in seen_d:
            toks = _audit_tokens(text) - brand_tokens
            if toks:
                seen_d.add(lab.lower())
                desire_opts.append((lab, toks))

    for a in ctx_avatars:
        nm = _clean_text(a.get("name"))
        if not nm or nm.lower() in seen_p:
            continue
        bits = [a.get("role"), a.get("emotional_driver"), *(a.get("pain_points") or []), *(a.get("hooks") or []), *(a.get("quotes") or [])]
        for ob in a.get("objections") or []:
            if isinstance(ob, dict):
                bits.append(ob.get("objection"))
        toks = set()
        for b in bits:
            toks |= _audit_tokens(b)
        toks -= brand_tokens
        seen_p.add(nm.lower())
        persona_opts.append((nm, toks))
        if a.get("emotional_driver"):
            _add_desire(a["emotional_driver"])
    if syn_is_real:
        for a in syn.get("customer_avatars") or []:
            if not isinstance(a, dict):
                continue
            nm = _clean_text(a.get("name"))
            if nm and nm.lower() not in seen_p:
                toks = set()
                for b in (a.get("psychographics"), a.get("core_desire"), a.get("main_objection"), a.get("best_categories")):
                    toks |= _audit_tokens(b)
                toks -= brand_tokens
                seen_p.add(nm.lower())
                persona_opts.append((nm, toks))
            if a.get("core_desire"):
                _add_desire(a["core_desire"])
    persona_opts = persona_opts[:6]
    desire_opts = desire_opts[:8]
    persona_names = [p for p, _ in persona_opts]

    records, sources = _audit_collect_records(root, ctx, brand_tokens)

    # Classify every record deterministically
    for r in records:
        hook_line = r.get("headline") or brand_grounding._first_hook_line(r.get("body") or "")
        full = _clean_text(f"{r.get('headline') or ''}. {r.get('body') or ''}").strip(". ")
        r["has_copy"] = len(full) >= 8
        if r["has_copy"]:
            toks = _audit_tokens(full) - brand_tokens
            r["hook_type"] = _audit_hook_type(hook_line or full, pain_tokens)
            r["awareness"] = r.get("awareness") or _audit_awareness(full, brand_tokens, pain_tokens)
            hint = (r.get("persona_hint") or "").lower()
            explicit = next((p for p in persona_names if hint and (hint == p.lower() or hint in p.lower() or p.lower() in hint)), "")
            r["persona"] = explicit or _audit_best_match(toks, persona_opts)
            r["desire"] = _audit_best_match(toks, desire_opts)
        else:
            r["hook_type"] = r["awareness"] = r["persona"] = r["desire"] = ""

    in_market = [r for r in records if r.get("in_market")]
    drafts = [r for r in records if not r.get("in_market")]
    with_copy = [r for r in in_market if r["has_copy"]]

    def _dim(key: str, values: list[str], field: str, needs_copy: bool = True) -> dict:
        rows = []
        for v in values:
            im = sum(1 for r in in_market if r.get(field) == v)
            dr = sum(1 for r in drafts if r.get(field) == v)
            rows.append({"value": v, "in_market": im, "drafts": dr, "status": "covered" if im else ("drafted" if dr else "gap")})
        pool = with_copy if needs_copy else [r for r in in_market if r.get("format") or r.get("has_copy")]
        not_clear = sum(1 for r in pool if not r.get(field))
        covered = sum(1 for x in rows if x["status"] == "covered")
        return {
            "key": key,
            "label": _AUDIT_DIM_LABELS[key],
            "help": _AUDIT_DIM_HELP[key],
            "values": rows,
            "covered": covered,
            "total": len(values),
            "coverage_pct": round(100 * covered / len(values)) if values else None,
            "not_clear": not_clear,
            "status": "ok" if values else "no_brand_data",
        }

    dimensions = {
        "personas": _dim("personas", persona_names, "persona"),
        "desires": _dim("desires", [d for d, _ in desire_opts], "desire"),
        "awareness": _dim("awareness", list(AWARENESS_STAGES), "awareness"),
        "hook_types": _dim("hook_types", list(AUDIT_HOOK_TYPES), "hook_type"),
        "formats": _dim("formats", list(AUDIT_FORMATS), "format", needs_copy=False),
    }

    # ---- Hook x Hold 2x2 on the brand's own past videos (rates from the ad library)
    vids = [
        r for r in in_market
        if r.get("format") == "Video" and r.get("hook_rate") is not None and r.get("hold_rate") is not None and (r.get("spend") or 0) > 0
    ]
    hook_hold: dict = {
        "status": "not_enough_data",
        "videos": len(vids),
        "help": (
            "Hook rate: the share of people shown the video who watched 3 seconds. Hold rate: the share of those who "
            "kept watching to the end. The lines are the middle value of your own videos."
        ),
        "quadrants": [],
        "needs": "At least 4 past videos with spend, and hook and hold rates in the ad library (sync your Meta data).",
    }
    if len(vids) >= 4:
        import statistics

        hook_mid = statistics.median([v["hook_rate"] for v in vids])
        hold_mid = statistics.median([v["hold_rate"] for v in vids])
        quad_defs = [
            ("keep", "Stops the scroll and keeps them", True, True, "Scale these. Make new versions that keep the same opening and middle."),
            ("fix_middle", "Stops the scroll, then loses them", True, False, "Keep the opening. Fix the middle: show the product working sooner."),
            ("fix_opening", "Weak opening, strong middle", False, True, "Keep the body. Test new opening lines from the hook pack."),
            ("drop", "Neither", False, False, "Stop making more like these."),
        ]
        quads = []
        for qid, qlabel, hi_hook, hi_hold, advice in quad_defs:
            members = [
                v for v in vids
                if (v["hook_rate"] >= hook_mid) == hi_hook and (v["hold_rate"] >= hold_mid) == hi_hold
            ]
            members.sort(key=lambda v: -(v.get("spend") or 0))
            quads.append({
                "id": qid,
                "label": qlabel,
                "high_hook": hi_hook,
                "high_hold": hi_hold,
                "count": len(members),
                "spend": round(sum(v.get("spend") or 0 for v in members), 2),
                "advice": advice,
                "examples": [
                    {
                        "name": _short_phrase(v.get("name") or v.get("headline") or "Video ad", 10),
                        "hook_rate_pct": round(100 * v["hook_rate"], 1),
                        "hold_rate_pct": round(100 * v["hold_rate"], 1),
                        "spend": round(v.get("spend") or 0, 2),
                    }
                    for v in members[:3]
                ],
            })
        hook_hold.update({
            "status": "ok",
            "hook_line_pct": round(100 * hook_mid, 1),
            "hold_line_pct": round(100 * hold_mid, 1),
            "quadrants": quads,
            "needs": "",
        })

    # ---- Andromeda diversity score (how different the ads look and read to Meta)
    div_pool = in_market if len(in_market) >= 3 else records
    div_copy = [r for r in div_pool if r.get("has_copy")]
    components: list[dict] = []

    def _component(key: str, label: str, values: list[str], field: str, pool: list[dict]) -> None:
        val = _audit_norm_entropy([sum(1 for r in pool if r.get(field) == v) for v in values], len(values))
        if val is not None:
            components.append({"key": key, "label": label, "value": round(val, 3)})

    _component("formats", "Formats", list(AUDIT_FORMATS), "format", [r for r in div_pool if r.get("format")])
    _component("hook_types", "Hook types", list(AUDIT_HOOK_TYPES), "hook_type", div_copy)
    _component("awareness", "Buyer stages", list(AWARENESS_STAGES), "awareness", div_copy)
    if len(persona_names) >= 2:
        _component("personas", "Buyers", persona_names, "persona", [r for r in div_copy if r.get("persona")])

    # Wording: group near-identical ads (Meta tends to treat them as one)
    clusters: list[dict] = []
    for r in div_copy[:400]:
        toks = _audit_tokens(f"{r.get('headline') or ''} {' '.join(str(r.get('body') or '').split()[:24])}")
        if len(toks) < 3:
            continue
        placed = False
        for c in clusters:
            inter = len(toks & c["toks"])
            union = len(toks | c["toks"]) or 1
            if inter / union >= 0.6:
                c["members"].append(r)
                placed = True
                break
        if not placed:
            clusters.append({"toks": toks, "members": [r]})
    n_clustered = sum(len(c["members"]) for c in clusters)
    if n_clustered >= 2:
        components.append({"key": "wording", "label": "Wording", "value": round(len(clusters) / n_clustered, 3)})
    near_dupes = [
        {
            "size": len(c["members"]),
            "examples": [_short_phrase(m.get("headline") or m.get("name") or "", 10) for m in c["members"][:3]],
        }
        for c in sorted(clusters, key=lambda c: -len(c["members"]))
        if len(c["members"]) >= 2
    ][:5]

    tags = ((grounding.get("creative_intelligence") or {}).get("tags_v2") or {})
    if int(tags.get("total_files") or 0) >= 3:
        look_vals = []
        for tk in ("shot_type", "setting"):
            dist = (tags.get("distributions") or {}).get(tk) or []
            cnts = [int(x.get("count") or 0) for x in dist if isinstance(x, dict)]
            if len(cnts) == 1 and cnts[0] > 0:
                look_vals.append(0.0)
            else:
                ev = _audit_norm_entropy(cnts, len(cnts))
                if ev is not None:
                    look_vals.append(ev)
        if look_vals:
            components.append({"key": "look", "label": "Look (from photo tags)", "value": round(sum(look_vals) / len(look_vals), 3)})

    if components:
        score = round(100 * sum(c["value"] for c in components) / len(components))
        band = "Wide spread" if score >= 70 else ("Some repeats" if score >= 45 else "Too alike")
    else:
        score, band = None, "Not enough ads yet"
    diversity = {
        "score": score,
        "band": band,
        "based_on": len(div_pool),
        "components": components,
        "near_duplicates": near_dupes,
        "help": (
            "Meta groups ads that look and read alike and shows only one of them. This score checks how spread out "
            "your ads are across formats, hook types, buyer stages, buyers, wording and look. 100 means every ad is different."
        ),
    }

    # ---- Gaps and next briefs, built from the brand's own words
    gaps: list[dict] = []
    for key in ("personas", "desires", "awareness", "hook_types", "formats"):
        for row in dimensions[key]["values"]:
            if key == "formats" and row["value"] not in AUDIT_GAP_FORMATS:
                continue
            if row["status"] != "covered":
                gaps.append({"dimension": key, "dimension_label": _AUDIT_DIM_LABELS[key], "value": row["value"], "status": row["status"]})
    ordered_gaps = [g for g in gaps if g["status"] == "gap"] + [g for g in gaps if g["status"] == "drafted"]

    ctx_av_names = {_clean_text(a.get("name")).lower(): a for a in ctx_avatars}
    usps = [_clean_text(u) for u in (ctx.get("usps") or []) if _clean_text(u)]
    phrases = [_clean_text(p) for p in (ctx.get("key_phrases") or []) if _clean_text(p)]
    briefs: list[dict] = []
    for g in ordered_gaps:
        if len(briefs) >= 6:
            break
        key, val = g["dimension"], g["value"]
        brief, example, params = "", "", {"mode": "static_sprint"}
        if key == "personas":
            av = ctx_av_names.get(val.lower()) or {}
            words = _audit_strip_quote(_sanitize_for_grounding(str((av.get("quotes") or av.get("hooks") or [""])[0]), grounding))
            pain = _sanitize_for_grounding(str((av.get("pain_points") or [""])[0]), grounding)
            brief = f"Make 3 ads for {val}." + (f" Show {mats['pname']} fixing this: {_short_phrase(pain, 14)}." if pain else "")
            example = f"\"{_short_phrase(words, 16)}\"" if words else ""
            params.update({"avatar": val if av else None, "angle": _short_phrase(pain or val, 12)})
        elif key == "desires":
            brief = f"Make 3 ads that sell this want: {val}. Show how {mats['pname']} gives it."
            example = f"{mats['pname']}: {_short_phrase(mats['benefit'], 10)}"
            params.update({"angle": val})
        elif key == "awareness":
            hl, _sub, _body, _cta = _static_copy_for_stage(val, prod, av_default, "", usps, phrases, 0, grounding=grounding)
            brief = f"Make ads for {_AUDIT_STAGE_PLAIN.get(val, val.lower())}."
            example = hl
            params.update({"angle": hl})
        elif key == "hook_types":
            example = _audit_example_for_hook(val, mats)
            if example:
                brief = f"Open 3 ads with a {val.lower()} hook."
            elif val == "Offer":
                brief = "Open 3 ads with an offer. Add your current offer to the brand files first; none was found."
            elif val == "Customer voice":
                brief = "Open 3 ads with a buyer's own words. Add real review quotes to the brand files first; none were found."
            elif val == "Proof or number":
                brief = "Open 3 ads with a real number. Add a number from your reviews or product specs first; none was found."
            else:
                brief = f"Open 3 ads with a {val.lower()} hook."
            params.update({"angle": example or None})
        elif key == "formats":
            if val == "Video":
                brief = "Start a video in Video Ads. Realistic AI UGC is the quickest first test."
                params = {"target": "video", "format_preset": "realistic_ugc"}
            elif val == "Carousel":
                brief = "Make a carousel. The product page set gives you 12 cards to pick from."
                params = {"mode": "pdp_factory"}
            else:
                brief = "Make a batch of still ads with Static Sprint."
                params = {"mode": "static_sprint"}
        if not brief:
            continue
        [brief_c, example_c], rcpt = _clean_and_receipt(
            [brief, example],
            grounding,
            rag_res,
            baseline_used=prod["name"],
        )
        briefs.append({
            "id": f"gap_{len(briefs) + 1:02d}",
            "dimension": key,
            "dimension_label": _AUDIT_DIM_LABELS[key],
            "target": val,
            "status": g["status"],
            "brief": brief_c,
            "example": example_c,
            "generate_params": {k: v for k, v in params.items() if v},
            "grounding_receipt": rcpt,
        })

    missing: list[str] = []
    src_counts = {s["key"]: s["count"] for s in sources}
    if not (src_counts.get("ad_copy_repo") or src_counts.get("warehouse") or src_counts.get("library_copy")):
        missing.append("No past ad copy found. Sync your Meta data or add your ad copy file so the check can read what you ran.")
    if not src_counts.get("library"):
        missing.append("No ad library yet. Sync your Meta data to get hook and hold rates for your videos.")
    if not persona_names:
        missing.append("No buyer types in your brand files. Fill in customer-avatars.md.")
    if not desire_opts:
        missing.append("No buyer wants in your brand files. Add an emotional driver for each buyer in customer-avatars.md.")

    total_cov = [d["coverage_pct"] for d in dimensions.values() if d["coverage_pct"] is not None]
    _, pack_receipt = _clean_and_receipt(
        [b["brief"] for b in briefs] or [f"{brand_name} creative check"],
        grounding,
        rag_res,
        baseline_used=prod["name"],
        extra_sources=[s["key"] for s in sources if s["count"]],
    )
    payload = _clean_obj({
        "ok": True,
        "brand_name": brand_name,
        "product": prod["name"],
        "created_at": _now_iso(),
        "ads_read": len(in_market),
        "ads_with_copy": len(with_copy),
        "drafts_read": len(drafts),
        "sources": sources,
        "missing": missing,
        "coverage_pct": round(sum(total_cov) / len(total_cov)) if total_cov else None,
        "dimensions": dimensions,
        "gaps": gaps,
        "hook_hold": hook_hold,
        "diversity": diversity,
        "next_briefs": briefs,
        "grounding_receipt": pack_receipt,
    })
    _write_json(_desk_dir(root) / "strategic_audit.json", payload)
    return payload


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
        size = "1024x1536" if ar in ("4:5", "9:16", "3:4") else ("1536x1024" if ar in ("1.91:1", "16:9") else "1024x1024")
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
            "headline": _cut(_clean_text(headlines[min(idx - 1, len(headlines) - 1)] if headlines else title), 40),
            "primary_texts": [_clean_text(t)[:800] for t in primary_texts[:5] if _clean_text(t)],
            "headlines": [_cut(_clean_text(h), 40) for h in headlines[:5] if _clean_text(h)],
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
    headlines = [_cut(str(it.get("headline") or ""), 40) for it in picked[:5]]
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


def _resolve_video_format_and_style(format_preset: str | None = None, style: str | None = None) -> tuple[str, str]:
    """Resolve bidirectional mapping between 6 Video Format Presets and VIDEO_STYLE_PRESETS."""
    fp_raw = str(format_preset or "").strip().lower().replace("-", "_").replace(" ", "_")
    st_raw = str(style or "").strip().lower().replace("-", "_").replace(" ", "_")
    if fp_raw in VIDEO_FORMAT_PRESETS:
        mapped_style = VIDEO_FORMAT_PRESETS[fp_raw]["style_id"]
        if st_raw and st_raw in VIDEO_STYLE_PRESETS and st_raw != "ugc" and st_raw != mapped_style:
            return fp_raw, st_raw
        return fp_raw, mapped_style
    if st_raw in VIDEO_STYLE_PRESETS:
        return _STYLE_TO_FORMAT_PRESET.get(st_raw, "realistic_ugc"), st_raw
    return "realistic_ugc", "ugc"


def _video_beat_budgets(duration_sec: int) -> list[int]:
    """Max spoken words per beat at 145 words a minute, using the same beat windows as the 5-beat spine."""
    hook_w = max(3, min(5, round(duration_sec * 0.12)))
    setup_w = max(5, round(duration_sec * 0.23))
    demo_w = max(5, round(duration_sec * 0.35))
    turn_w = max(4, round(duration_sec * 0.16))
    t1, t2, t3 = hook_w, hook_w + setup_w, hook_w + setup_w + demo_w
    t4 = min(duration_sec - 3, t3 + turn_w)
    bounds = [(0, t1), (t1, t2), (t2, t3), (t3, t4), (t4, duration_sec)]
    return [int(math.floor(max(1, b - a) * 145 / 60)) + 2 for a, b in bounds]


def _write_video_script(
    root: Path,
    *,
    ctx: dict,
    prod: dict,
    av: dict,
    grounding: dict,
    style: str,
    fmt: str,
    platform: str,
    duration_sec: int,
    idea: dict,
    title: str,
    use_ai: bool,
    ai_caller=None,
    checker=None,
) -> dict:
    """AI writes the 5 beats of a video ad (and 2 extra opening hooks) to the style's rules and word budget."""
    preset = VIDEO_STYLE_PRESETS.get(style, VIDEO_STYLE_PRESETS["ugc"])
    budgets = _video_beat_budgets(duration_sec)
    style_rule = {
        "animation_pixar": "The product talks in first person about its day. Never say \"you\".",
        "ai_satisfying_hook": "There is no voiceover. Each beat is a short on-screen visual direction, not spoken words.",
        "podcast": "Two people talk, a Host and a Guest. Start each line with Host: or Guest:.",
        "cgi_doc": "A calm narrator explains how the product works, like a short documentary.",
    }.get(style, "One real person talks to camera like a friend: contractions, plain words, no hype.")
    sc_idea = idea.get("bare_bones_script") if isinstance(idea.get("bare_bones_script"), dict) else {}
    plat_label = {"google": "YouTube and Google", "both": "Meta and YouTube"}.get(platform, "Instagram and Facebook Reels")
    brief = "\n".join(p for p in [
        f"Write a {duration_sec} second {preset['label']} video ad for {_clean_text(prod.get('name'))} on {plat_label}.",
        f"Look and feel: {preset.get('tagline') or ''}",
        style_rule,
        "Five beats in this order: Hook (stops the scroll), Setup (the real problem), Demo (the product doing its job), "
        "Turn (an honest underclaim, no hype), CTA (a soft next step).",
        "Word budget per beat at 145 words a minute: " + ", ".join(
            f"{name} max {n}" for name, n in zip(("Hook", "Setup", "Demo", "Turn", "CTA"), budgets)) + ".",
        f"Working title from the owner: {title}." if title else "",
        (f"Media buyer idea to build on: {_clean_text(idea.get('title'))}. Hook: "
         f"{_clean_text(sc_idea.get('hook_0_3s') or idea.get('one_line_hook'))}. Body: "
         f"{_clean_text(sc_idea.get('body_3_12s') or idea.get('angle'))}. Proof: {_clean_text(sc_idea.get('proof_offer_12_20s'))}. "
         f"CTA: {_clean_text(sc_idea.get('cta_end'))}.") if idea else "",
        "Also write 2 more opening hooks, each with a different tactic from the first.",
    ] if p)
    schema = ('{"title": "short working title", "beats": {"Hook": "...", "Setup": "...", "Demo": "...", "Turn": "...", '
              '"CTA": "..."}, "hook_variants": [{"tactic": "plain name", "awareness": "buyer stage", "line": "..."}]}')
    banned = [w for w in (preset.get("banned_words") or []) if not str(w).isupper()]
    return _write_creative_copy(
        root, job=f"video ad script ({fmt})", brief=brief, schema=schema, ctx=ctx, prod=prod, av=av,
        grounding=grounding, extra_facts={"video_length_seconds": duration_sec}, extra_banned_words=banned,
        use_ai=use_ai, ai_caller=ai_caller, checker=checker,
    )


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
    platform: str = "meta",
    format_preset: str | None = None,
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
) -> dict:
    plat = _normalize_platform(platform)
    pmeta = VIDEO_PLATFORM_META[plat]
    eff_fmt, eff_style = _resolve_video_format_and_style(format_preset, style)
    copy_label: dict = {"copy_source": "owner", "copy_model": "", "brand_check": None,
                        "copy_notes": ["This is your pasted script, split into beats. Em dashes and banned words "
                                       "were cleaned; nothing was rewritten by AI."]}
    ai_hook_variants: list[dict] = []
    ai_title = ""
    grounding, rag_res = _get_grounding_and_rag(
        root,
        f"ugc video script {eff_fmt} {prod.get('name') or ''} {av.get('name') or ''}",
        product=prod.get("name"),
        avatar=av.get("name"),
    )
    mats = _grounding_materials(grounding, prod, av)
    pname = _short_phrase(mats["pname"] or "our product", 10)
    pain = _short_phrase(mats["pains"][0], 14)
    benefit = _short_phrase(mats["benefit"], 14)
    features = _short_phrase(mats["features"], 12)
    rebuttal = _short_phrase(mats["rebuttals"][0], 14)
    hist = _historical_video_signals(root)
    idea = idea_payload if isinstance(idea_payload, dict) else {}
    sc_idea = idea.get("bare_bones_script") if isinstance(idea.get("bare_bones_script"), dict) else {}

    ref_scripts = mats["ref_scripts"]
    ref_hook = _sanitize_for_grounding((ref_scripts[0].get("hook") if ref_scripts else "") or "", grounding)
    ref_body = _sanitize_for_grounding((ref_scripts[0].get("script_text") if ref_scripts else "") or "", grounding)
    win_hook = mats["win_hooks"][0] if mats["win_hooks"] else ""
    quote_line = mats["quotes"][0] if mats["quotes"] else ""
    trust_line = mats["trust"][0] if mats["trust"] else ""
    offer_line = mats["offers"][0] if mats["offers"] else ""
    exp_note = mats["exp_notes"][0] if mats["exp_notes"] else ""

    if source_mode == "paste" and _clean_text(raw_script):
        spoken = _sanitize_for_grounding(raw_script, grounding)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", spoken) if s.strip()]
        n = len(sentences)
        hook_line = sentences[0] if n >= 1 else f"Wait, look at {pname}."
        setup_line = " ".join(sentences[1: max(2, n // 3)]) if n >= 2 else f"I kept running into {pain.lower()}."
        demo_line = " ".join(sentences[max(2, n // 3): max(3, (2 * n) // 3)]) if n >= 3 else f"Then I tested {pname} with {features}."
        turn_line = sentences[-2] if n >= 4 else "Nothing dramatic, it just stays steady every day."
        cta_line = sentences[-1] if n >= 2 else f"Worth checking out {pname} if you run into that too."
        beats_outline = {
            "Hook": hook_line,
            "Setup": setup_line,
            "Demo": demo_line,
            "Turn": turn_line,
            "CTA": cta_line,
        }
    else:
        idea_hook = _sanitize_for_grounding(sc_idea.get("hook_0_3s") or idea.get("one_line_hook") or "", grounding)
        idea_body = _sanitize_for_grounding(sc_idea.get("body_3_12s") or idea.get("angle") or "", grounding)
        idea_proof = _sanitize_for_grounding(sc_idea.get("proof_offer_12_20s") or "", grounding)
        idea_cta = _sanitize_for_grounding(sc_idea.get("cta_end") or "", grounding)

        if eff_style == "animation_pixar":
            # Talking Object rule: first person POV, never use "you"
            hook_line = idea_hook or ref_hook or f"Another morning on this counter while thin alternatives leave {pain.lower()}."
            setup_line = idea_body or f"Every day people blame themselves instead of noticing why {pain.lower()} keeps repeating."
            demo_line = idea_proof or f"{pname} holds steady with {features.lower()}, so {benefit.lower()}."
            turn_line = f"Nothing flashy. Just consistent performance backed by {rebuttal.lower()}."
            cta_line = idea_cta or "Some daily tools are built to outlast the morning rush."
        elif eff_style == "cgi_doc":
            hook_line = idea_hook or win_hook or f"Here is why {pain.lower()} happens even after spending more."
            setup_line = idea_body or (ref_body[:140] if ref_body else f"The weak link sits inside standard builds that ignore {features.lower()}.")
            demo_line = idea_proof or f"{pname} changes the mechanism with {features.lower()}, delivering {benefit.lower()}."
            turn_line = f"In daily use, {rebuttal.lower()}, not just a first-day claim."
            cta_line = idea_cta or f"See the side-by-side breakdown for {pname} on the site."
        elif eff_style == "ai_satisfying_hook":
            hook_line = idea_hook or f"Visual-only 5s pattern interrupt: real-time tactile close-up of {pname} in natural light."
            setup_line = idea_body or f"Show the crisp physical motion around {features.lower()} with zero narrator voiceover."
            demo_line = idea_proof or f"Hold on the ASMR sensory contact beat highlighting {benefit.lower()}."
            turn_line = "Clean settle onto natural surface, letting texture and light carry the proof."
            cta_line = idea_cta or f"Minimal clean end-card cue: {pname}."
        elif eff_style == "podcast":
            hook_line = idea_hook or ref_hook or f"Wait, why did nobody test {pname} against {pain.lower()} sooner?"
            setup_line = idea_body or f"Guest: Honestly I thought every option was the same until {pain.lower()} finally stopped."
            demo_line = idea_proof or f"Host points to {pname} on desk: look at the {features.lower()}, that explains why {benefit.lower()}."
            turn_line = f"Guest: Not overnight hype, just {rebuttal.lower()}."
            cta_line = idea_cta or f"Check {pname} directly on the site if you want the full spec breakdown."
        else:
            hook_line = idea_hook or ref_hook or win_hook or f"Okay so I tried {pname} after dealing with {pain.lower()}."
            setup_line = idea_body or (
                quote_line if quote_line
                else (ref_body[:140] if ref_body else "I'd tried other picks that felt fine at first and then fell short.")
            )
            demo_line = idea_proof or f"Right away you see the {features.lower()}, and {benefit.lower()}."
            turn_line = f"Not dramatic, just consistent every single morning. Even better, {rebuttal.lower()}."
            cta_line = idea_cta or (
                f"Worth checking {pname} on the site if {pain.lower()} bugs you too."
                + (f" ({offer_line})" if offer_line else "")
            )

        beats_outline = {
            "Hook": hook_line,
            "Setup": setup_line,
            "Demo": demo_line,
            "Turn": turn_line,
            "CTA": cta_line,
        }
        # The script itself: AI writes it; the beats above are the fact-only fallback.
        copy_res = _write_video_script(
            root, ctx=ctx, prod=prod, av=av, grounding=grounding, style=eff_style, fmt=eff_fmt, platform=plat,
            duration_sec=duration_sec, idea=idea, title=title, use_ai=use_ai, ai_caller=ai_caller, checker=checker,
        )
        ai_beats = 0
        if copy_res.get("ok"):
            data = copy_res.get("data") or {}
            raw_beats = data.get("beats") if isinstance(data.get("beats"), dict) else {}
            for k in beats_outline:
                line = _clean_text(raw_beats.get(k) or raw_beats.get(k.lower()) or "")
                if line:
                    beats_outline[k] = line
                    ai_beats += 1
            ai_title = _clean_text(data.get("title"))
            ai_hook_variants = [
                {"tactic": _clean_text(r.get("tactic")) or "AI hook", "awareness": _clean_text(r.get("awareness")) or "Problem Aware",
                 "line": _clean_text(r.get("line"))}
                for r in _ai_rows(data, "hook_variants") if _clean_text(r.get("line"))
            ][:2]
        copy_label = _copy_label(
            copy_res,
            [f"{5 - ai_beats} of 5 beats came from the fact-only template because the AI line was taken out or "
             "missing." if 0 < ai_beats < 5 else ""],
            used_ai=ai_beats > 0,
        )
        spoken = "\n\n".join(f"[{k}] {v}" for k, v in beats_outline.items())

    preset = VIDEO_STYLE_PRESETS.get(eff_style, VIDEO_STYLE_PRESETS["ugc"])
    # Enforce style-specific banned words first
    for bw in preset.get("banned_words") or []:
        rep = "vivid" if bw == "cinematic" else ("real-time" if "slow" in bw or "time-lapse" in bw else "reliable")
        spoken = re.sub(rf"\b{re.escape(bw)}\b", rep, spoken, flags=re.I)
        for bk in list(beats_outline.keys()):
            beats_outline[bk] = re.sub(rf"\b{re.escape(bw)}\b", rep, beats_outline[bk], flags=re.I)

    cleaned_vals, receipt = _clean_and_receipt(
        [
            beats_outline["Hook"],
            beats_outline["Setup"],
            beats_outline["Demo"],
            beats_outline["Turn"],
            beats_outline["CTA"],
        ],
        grounding,
        rag_res,
        baseline_used=ref_hook or win_hook or pname,
        extra_sources=["historical_video_signals"] if hist.get("top_hooks") else None,
    )
    beats_outline = {
        "Hook": cleaned_vals[0],
        "Setup": cleaned_vals[1],
        "Demo": cleaned_vals[2],
        "Turn": cleaned_vals[3],
        "CTA": cleaned_vals[4],
    }
    if source_mode != "paste" or not _clean_text(raw_script):
        spoken = "\n\n".join(f"[{k}] {v}" for k, v in beats_outline.items())
    else:
        spoken = _clean_text_unit(spoken, grounding)

    hook_w = max(3, min(5, round(duration_sec * 0.12)))
    setup_w = max(5, round(duration_sec * 0.23))
    demo_w = max(5, round(duration_sec * 0.35))
    turn_w = max(4, round(duration_sec * 0.16))
    t1, t2, t3, t4 = hook_w, hook_w + setup_w, hook_w + setup_w + demo_w, min(duration_sec - 3, hook_w + setup_w + demo_w + turn_w)

    five_beat_spine = [
        {
            "beat": "Hook",
            "teep_phase": "Trigger",
            "time_range": f"0-{t1}s",
            "spoken_line": beats_outline["Hook"],
            "delivery_cue": "Immediate eye contact or physical action in frame 1; conversational contractions.",
            "shot_cue": f"Close handheld or product-in-hand framing ({pmeta['hook_pacing_cue']}).",
        },
        {
            "beat": "Setup",
            "teep_phase": "Emotion",
            "time_range": f"{t1}-{t2}s",
            "spoken_line": beats_outline["Setup"],
            "delivery_cue": "Honest skepticism, slight pause before showing product.",
            "shot_cue": "Medium everyday room shot showing real routine friction.",
        },
        {
            "beat": "Demonstration",
            "teep_phase": "Evidence",
            "time_range": f"{t2}-{t3}s",
            "spoken_line": beats_outline["Demo"],
            "delivery_cue": "Specific tactile callout; natural pacing (~145 WPM).",
            "shot_cue": f"Tight hands-on macro proof of {pname} ({features}).",
        },
        {
            "beat": "Turn",
            "teep_phase": "Evidence",
            "time_range": f"{t3}-{t4}s",
            "spoken_line": beats_outline["Turn"],
            "delivery_cue": "Understated honest underclaim; zero infomercial hype.",
            "shot_cue": "Candid reaction nod + clean product resting on surface.",
        },
        {
            "beat": "CTA",
            "teep_phase": "Payoff",
            "time_range": f"{t4}-{duration_sec}s",
            "spoken_line": beats_outline["CTA"],
            "delivery_cue": "Soft recommendation tone, relaxed shrug or smile.",
            "shot_cue": f"Clean product lockup in lower foreground ({offer_line or trust_line or 'Brand storefront'}).",
        },
    ]
    # Plain labels for the 5-beat UGC spine + a spoken-length check (words that fit the beat at 145 words a minute)
    beat_bounds = [(0, t1), (t1, t2), (t2, t3), (t3, t4), (t4, duration_sec)]
    for spine_beat, (label, _key), (b_start, b_end) in zip(five_beat_spine, UGC_SPINE_BEATS, beat_bounds):
        secs = max(1, int(b_end) - int(b_start))
        words = len(re.findall(r"\S+", spine_beat["spoken_line"] or ""))
        max_words = int(math.floor(secs * 145 / 60)) + 2
        spine_beat["label"] = label
        spine_beat["seconds"] = secs
        spine_beat["spoken_words"] = words
        spine_beat["max_words"] = max_words
        spine_beat["fits_time"] = words <= max_words

    teep_timeline = [
        {"phase": "Trigger", "window": f"0-{t1}s", "goal": "Interrupt feed & name the exact moment", "proof": beats_outline["Hook"]},
        {"phase": "Emotion", "window": f"{t1}-{t2}s", "goal": "Mirror buyer skepticism & daily friction", "proof": beats_outline["Setup"]},
        {"phase": "Evidence", "window": f"{t2}-{t4}s", "goal": "Show mechanism + honest underclaim turn", "proof": f"{beats_outline['Demo']} {beats_outline['Turn']}"},
        {"phase": "Payoff", "window": f"{t4}-{duration_sec}s", "goal": "Deliver resolved outcome & soft next step", "proof": beats_outline["CTA"]},
    ]

    delivery_notes = {
        "format_preset": eff_fmt,
        "shooting_style": "iPhone handheld natural daylight" if eff_style == "ugc" else preset["label"],
        "delivery_style": "Conversational off-notes with contractions" if eff_style != "ai_satisfying_hook" else "Pure visual ASMR (no spoken VO)",
        "story_type": "Skeptic-to-convert routine test" if eff_style in ("ugc", "podcast") else preset["label"],
        "one_specific_anchor": exp_note or quote_line or f"Daily use of {pname}",
        "voice_direction": mats.get("avatar_role") or "Warm, candid, practical",
        "pace_wpm": 145,
    }

    hook_variants = [
        {
            "tactic": "Direct Problem Callout",
            "awareness": "Problem Aware",
            "line": beats_outline["Hook"],
        },
        {
            "tactic": "Skeptic Turnaround",
            "awareness": "Solution Aware",
            "line": _clean_text_unit(f"I almost skipped {pname} until I tested how it handled {pain.lower()}.", grounding),
        },
        {
            "tactic": "Proof & Specifics",
            "awareness": "Product Aware",
            "line": _clean_text_unit(
                (hist["top_hooks"][0] if hist["top_hooks"] else (win_hook or f"What held up after real daily use of {pname}.")),
                grounding,
            ),
        },
    ]
    if ai_hook_variants:
        hook_variants = [hook_variants[0], *[
            {**hv, "line": _clean_text_unit(hv["line"], grounding)} for hv in ai_hook_variants
        ]]

    return _clean_obj({
        **copy_label,
        "source_mode": source_mode,
        "format_preset": eff_fmt,
        "platform": plat,
        "hook_pacing_cue": pmeta["hook_pacing_cue"],
        "orientation_hint": pmeta["orientation_hint"],
        "title": _clean_text(title or idea.get("title") or ai_title or f"{pname} - {preset['label']}"),
        "duration_sec": duration_sec,
        "spoken_script": spoken,
        "beat_outline": beats_outline,
        "five_beat_spine": five_beat_spine,
        "ugc_spine": [label for label, _key in UGC_SPINE_BEATS],
        "teep_timeline": teep_timeline,
        "delivery_notes": delivery_notes,
        "hook_variants": hook_variants,
        "grounding_receipt": receipt,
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
    elif style_id == "ai_satisfying_hook":
        sheets.append({
            "id": "prop_world_surface",
            "name": f"{ctx.get('brand_name') or 'Brand'} Tactile Environment",
            "role": "brand_world",
            "appearance": f"Real-time natural surface and morning window light setting matching {pname} physical world, zero human faces or avatars.",
            "wardrobe": "Natural stone, warm timber, authentic brand surface texture",
            "lighting": preset["lighting_rules"],
            "consistency_token": "WORLD_ENV_01",
            "negative_prompt": preset["negative_prompt"],
            "image_prompt": _clean_text(f"Hyper-realistic empty physical environment plate for {pname}, {preset['visual_bible']}, {preset['lighting_rules']}."),
            "reference_image_url": None,
        })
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


def _slice_5s_storyboard(
    duration_sec: int,
    script_data: dict,
    prod: dict,
    style_id: str,
    char_sheets: list[dict],
    platform: str = "meta",
) -> list[dict]:
    """Slice script into exact contiguous 5-second beats covering 0 to duration_sec."""
    plat = _normalize_platform(platform)
    pmeta = VIDEO_PLATFORM_META[plat]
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
            plat_hook_note = (
                f" ({pmeta['hook_pacing_cue']}; {pmeta['orientation_hint']})"
                if plat in ("google", "both") else ""
            )
            action = f"{lead_tok} speaks directly to camera with raised-eyebrow curiosity; natural room background, no logo clutter.{plat_hook_note}"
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


def _build_shot_architect_storyboard(
    prod: dict,
    preset: dict,
    lead: dict,
    storyboard: list[dict],
    plat: str,
) -> list[dict]:
    """Generate 4 Nuova Era Shot Architect camera setups varying distance, lens, witness position, and action."""
    pname = _clean_text(prod.get("name") or "Product")
    pdesc = _clean_text(prod.get("what_it_is") or pname)
    feats = _clean_text(prod.get("key_features") or prod.get("core_benefit") or "exact material finish")
    lead_name = _clean_text(lead.get("name") or "Creator")
    lead_app = _clean_text(lead.get("appearance") or "Natural everyday creator")
    is_no_avatar = preset.get("id") == "ai_satisfying_hook"

    setups = [
        (
            "CLOSE · 24MM · COUNTERTOP EDGE",
            "24mm close witness shot from countertop height angled slightly upward",
            f"Handheld natural framing resting beside {pname} as {'morning light sweeps across' if is_no_avatar else lead_name + ' leans in with raised curiosity'}",
            f"Physical reality of {pname} ({pdesc}), subtle foreground edge blur, natural skin pores and crisp label edges.",
        ),
        (
            "MEDIUM · 50MM · ACROSS TABLE",
            "50mm eye-level witness position across the tabletop",
            f"{'Real-time tactile motion showing ' + pname + ' in use' if is_no_avatar else lead_name + ' (' + lead_app + ') demonstrating ' + pname + ' mid-routine'}",
            "True-to-life window key light casting soft contact shadows; authentic lived-in background with zero studio gloss.",
        ),
        (
            "MACRO · 85MM · TEXTURE & MECHANISM",
            "85mm tight macro isolation angled 35 degrees onto the active feature",
            f"Extreme surface close-up highlighting {feats} and real tactile physics in motion",
            f"Shallow optical depth isolating {pname} material grain, condensation/texture, and clean edges.",
        ),
        (
            "WIDE · 35MM · DOORWAY WITNESS",
            "35mm observational doorway framing pulling back into full room context",
            f"{'Clean resting hero lockup of ' + pname + ' anchored in calm daylight' if is_no_avatar else lead_name + ' setting ' + pname + ' down with an understated nod of confidence'}",
            "Balanced room atmosphere, honest everyday props, natural color rendition, real photograph finish.",
        ),
    ]

    shots: list[dict] = []
    for idx, (label, camera_pos, action_line, feel_line) in enumerate(setups):
        beat_ref = storyboard[min(idx, len(storyboard) - 1)] if storyboard else {}
        tr = beat_ref.get("time_range") or f"{idx * 5}-{(idx + 1) * 5}s"
        prompt = _clean_text(
            f"[{label}] {camera_pos} during {tr} ({plat}). "
            f"{action_line}. "
            f"Lighting: {preset['lighting_rules']} "
            f"World & Feel: {feel_line} Real photograph, natural optics, zero em dashes."
        )
        for bw in preset.get("banned_words") or []:
            rep = "vivid" if bw == "cinematic" else ("real-time" if "slow" in bw or "time-lapse" in bw else "reliable")
            prompt = re.sub(rf"\b{re.escape(bw)}\b", rep, prompt, flags=re.I)
        shots.append({
            "shot_number": idx + 1,
            "camera_label": label,
            "time_range": tr,
            "prompt": prompt,
        })
    return _clean_obj(shots)


def _build_elevenlabs_vo(
    storyboard: list[dict],
    preset: dict,
    prod: dict,
) -> dict:
    """Format ElevenLabs-ready VO lines with subtle performance tags, pauses, and stability guidance (zero em dashes)."""
    style_id = preset.get("id") or "ugc"
    is_no_vo = style_id == "ai_satisfying_hook"
    role_tags = {
        "Hook": "[curious]",
        "Setup": "[conversational]",
        "Demo": "[focused]",
        "Turn": "[calm]",
        "CTA": "[warm]",
    }
    stability = 0.42 if style_id in ("ugc", "podcast", "animation_pixar") else 0.68
    lines: list[dict] = []
    script_lines: list[str] = []
    for b in storyboard:
        role = b.get("conversion_role") or "Beat"
        tag = role_tags.get(role, "[natural]")
        raw_vo = _clean_text(b.get("dialogue_vo") or "")
        if is_no_vo:
            formatted = f"[ASMR SFX only, no voiceover] <{b.get('sfx') or 'Crisp tactile product contact'}>"
        else:
            # Add natural hesitation pause if sentence has comma break, zero em dashes
            paced = re.sub(r",\s+", ", ... ", raw_vo, count=1) if len(raw_vo.split()) >= 8 else raw_vo
            formatted = f"{tag} {paced}"
        for bw in preset.get("banned_words") or []:
            rep = "vivid" if bw == "cinematic" else ("real-time" if "slow" in bw or "time-lapse" in bw else "reliable")
            formatted = re.sub(rf"\b{re.escape(bw)}\b", rep, formatted, flags=re.I)
        lines.append({
            "beat_number": b.get("beat_number"),
            "time_range": b.get("time_range"),
            "conversion_role": role,
            "tag": tag if not is_no_vo else "[SFX]",
            "line": _clean_text(formatted),
        })
        script_lines.append(f"[{b.get('time_range')}] {lines[-1]['line']}")

    return _clean_obj({
        "voice_direction": (
            f"Pure diegetic ASMR sound design for {prod.get('name') or 'product'}, no spoken VO."
            if is_no_vo else
            f"Conversational everyday voice (~145 WPM), contractions intact, honest underclaim on Turn beat ({preset['label']})."
        ),
        "stability": stability,
        "similarity_boost": 0.78,
        "style": 0.25 if style_id == "ugc" else 0.35,
        "lines": lines,
        "full_vo_script": "\n\n".join(script_lines),
    })


def _compile_stage6_prompts(
    ctx: dict,
    prod: dict,
    style_id: str,
    char_sheets: list[dict],
    storyboard: list[dict],
    platform: str = "meta",
) -> dict:
    plat = _normalize_platform(platform)
    pmeta = VIDEO_PLATFORM_META[plat]
    preset = VIDEO_STYLE_PRESETS.get(style_id, VIDEO_STYLE_PRESETS["ugc"])
    pname = _clean_text(prod.get("name") or "Product")
    lead = char_sheets[0] if char_sheets else {"name": "Lead", "appearance": "Natural creator", "consistency_token": "CHAR_1"}
    prod_sheet = next((c for c in char_sheets if c.get("role") == "hero_product"), None)

    ref_roles_lines = [
        f"@image1 defines {_clean_text(lead.get('name'))} ({_clean_text(lead.get('appearance'))}). Do not alter proportions or face."
    ]
    if prod_sheet:
        ref_roles_lines.append(
            f"@image2 defines {_clean_text(prod_sheet.get('name'))} ({_clean_text(prod_sheet.get('appearance'))}). Do not distort labels or colorway."
        )
    ref_legend = "\n".join(ref_roles_lines)

    aspect_tag = "16:9 / 9:16 Shorts" if plat == "google" else ("9:16 + 16:9" if plat == "both" else preset["aspect_ratio"])
    pacing_line = f" Pacing & Framing: {pmeta['hook_pacing_cue']} ({pmeta['orientation_hint']})." if plat in ("google", "both") else ""

    per_beat: list[dict] = []
    seedance_blocks: list[str] = []
    timeline_lines: list[str] = []

    for b in storyboard:
        tr = b["time_range"]
        ts_bracket = f"[00:{b['start_sec']:02d}-00:{b['end_sec']:02d}]"
        typed_audio = (
            f"<{b['sfx']}>"
            if style_id == "ai_satisfying_hook"
            else f"<{b['sfx']}> {{{b['dialogue_vo']}}} 【{b['on_screen_text']}】"
        )
        timeline_lines.append(
            f"{ts_bracket} {b['shot_type']}. {b['camera_movement']}. {b['subject_action']} {typed_audio}"
        )
        seedance_p = _clean_text(
            f"[Reference Roles]\n{ref_legend}\n\n"
            f"[Global Setting]\n{aspect_tag} | 5s | {preset['label']}.{pacing_line} "
            f"{preset['visual_bible']} {preset['lighting_rules']} {preset['camera_rules']}\n\n"
            f"[Character Styling]\n{lead.get('consistency_token')}: {_clean_text(lead.get('appearance'))}; "
            f"retaining true micro-pores and natural texture.\n\n"
            f"[Timestamp Storyboard]\n"
            f"{ts_bracket} {b['shot_type']}. {b['camera_movement']}. {b['subject_action']} {typed_audio}\n\n"
            f"[Negative Prompts]\nNo BGM, {preset['negative_prompt']}, zero em dashes."
        )
        higgsfield_p = _clean_text(
            f"Model: Higgsfield / Seedance 2.5 | Aspect: {aspect_tag} | Duration: 5s | Beat {b['beat_number']} ({tr}){pacing_line}\n"
            f"Subject & Props: {lead.get('consistency_token')} + {pname}\n"
            f"Motion & Camera: {b['camera_movement']} ({b['shot_type']})\n"
            f"Scene Action: {b['subject_action']} | Speech: \"{b['dialogue_vo']}\"\n"
            f"Style Lock: {preset['visual_bible']}\n"
            f"Negative Prompt: {preset['negative_prompt']}"
        )
        veo3_p = _clean_text(
            f"{aspect_tag} 5-second video clip ({tr}). {preset['visual_bible']}{pacing_line} "
            f"Camera: {b['camera_movement']}. Lighting: {preset['lighting_rules']}. "
            f"Action: {b['subject_action']} Spoken line in natural tone: \"{b['dialogue_vo']}\" "
            f"Ambient audio: {b['sfx']}. Exclude: {preset['negative_prompt']}."
        )
        kling_p = _clean_text(
            f"[Kling {aspect_tag} | 5s | {tr}] {b['shot_type']}, {b['camera_movement']}.{pacing_line} "
            f"{b['subject_action']} Keep {lead.get('consistency_token')} and {pname} consistent. "
            f"Style: {preset['visual_bible']} | Negative: {preset['negative_prompt']}"
        )

        # Enforce banned words per style (notably never "cinematic" in ugc or "slow motion" in satisfying hooks)
        for bw in preset.get("banned_words") or []:
            rep = "vivid" if bw == "cinematic" else ("real-time" if "slow" in bw or "time-lapse" in bw else "reliable")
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

    seedance_2_5_full = _clean_text(
        f"[Reference Roles]\n{ref_legend}\n\n"
        f"[Global Setting]\n{aspect_tag} | {preset['label']}.{pacing_line} "
        f"{preset['visual_bible']} {preset['lighting_rules']} Camera doctrine: {preset['camera_rules']}\n\n"
        f"[Character Styling]\n{_clean_text(lead.get('name'))}: {_clean_text(lead.get('appearance'))}; "
        f"retaining true micro-pores and natural skin texture.\n\n"
        f"[Core Performance]\nGrounded everyday conviction on {pname} - NOT infomercial hype or stiff teleprompter delivery.\n\n"
        f"[Timestamp Storyboard]\n" + "\n".join(timeline_lines) + "\n\n"
        f"[Negative Prompts]\nNo BGM, {preset['negative_prompt']}, zero em dashes."
    )
    for bw in preset.get("banned_words") or []:
        rep = "vivid" if bw == "cinematic" else ("real-time" if "slow" in bw or "time-lapse" in bw else "reliable")
        seedance_2_5_full = re.sub(rf"\b{re.escape(bw)}\b", rep, seedance_2_5_full, flags=re.I)

    shot_architect = _build_shot_architect_storyboard(prod, preset, lead, storyboard, plat)
    elevenlabs_vo = _build_elevenlabs_vo(storyboard, preset, prod)

    return _clean_obj({
        "aspect_ratio": aspect_tag,
        "platform": plat,
        "hook_pacing_cue": pmeta["hook_pacing_cue"],
        "orientation_hint": pmeta["orientation_hint"],
        "style_id": style_id,
        "seedance_2_5_prompt": seedance_2_5_full,
        "shot_architect_storyboard": shot_architect,
        "elevenlabs_vo": elevenlabs_vo,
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
                "format_preset": d.get("format_preset") or _STYLE_TO_FORMAT_PRESET.get(str(d.get("style") or "ugc"), "realistic_ugc"),
                "platform": d.get("platform") or "meta",
                "duration_sec": d.get("duration_sec"),
                "current_stage": d.get("current_stage", 1),
                "source_mode": d.get("source_mode"),
                "grounding_receipt": d.get("grounding_receipt"),
                "updated_at": d.get("updated_at"),
                "sent_to_launch": bool(d.get("sent_to_launch")),
            })
        except (OSError, ValueError):
            continue
    return out


def get_video_state(root: Path, project_id: str | None = None) -> dict:
    root = Path(root)
    ctx = brand_brain.compile_context(root, "video")
    # This screen shows grounding only, so the playbook card search is skipped.
    grounding = _clean_obj(brand_grounding.build_grounding_packet(root))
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
    latest_hooks = _read_json(_desk_dir(root) / "hook_pack.json", None)
    latest_audit = _read_json(_desk_dir(root) / "strategic_audit.json", None)
    return {
        "brand_name": ctx["brand_name"],
        "brain_hash": ctx["brain_hash"],
        "products": ctx["products"].get("catalog") or [],
        "hero_product": ctx["hero_product"],
        "avatars": ctx["avatars"] or [],
        "avatars_registry": _seed_selectable_avatars(root, ctx),
        "style_presets": list(VIDEO_STYLE_PRESETS.values()),
        "format_presets": list(VIDEO_FORMAT_PRESETS.values()),
        "grounding_coverage": grounding.get("coverage") or {},
        "latest_hook_pack": latest_hooks,
        "latest_strategic_audit": latest_audit,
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
    platform: str = "meta",
    format_preset: str | None = None,
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
) -> dict:
    """Create a 6-stage video project with a 5-beat UGC spine and Seedance 2.5 prompts. The script is written by AI and
    checked against the Brand Brain facts; the fact-only template is the labelled fallback."""
    root = Path(root)
    plat = _normalize_platform(platform)
    pmeta = VIDEO_PLATFORM_META[plat]
    sm = str(source_mode or "scratch").strip().lower()
    if sm not in ("scratch", "paste", "from_idea"):
        raise ValueError("source_mode must be 'scratch', 'paste', or 'from_idea'")

    eff_format_preset, style_id = _resolve_video_format_and_style(format_preset, style)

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
        platform=plat,
        format_preset=eff_format_preset,
        use_ai=use_ai,
        ai_caller=ai_caller,
        checker=checker,
    )
    stage2 = {
        "selected_avatar_id": av_selected["id"],
        "selected_avatar": av_selected,
        "available_avatars": avatars_reg,
    }
    stage3 = {
        "selected_style": style_id,
        "format_preset": eff_format_preset,
        "preset": VIDEO_STYLE_PRESETS[style_id],
    }
    stage4 = _build_stage4_character_sheets(root, ctx, prod, av_selected, style_id, stage1)
    stage5 = _slice_5s_storyboard(d_sec, stage1, prod, style_id, stage4, platform=plat)
    stage6 = _compile_stage6_prompts(ctx, prod, style_id, stage4, stage5, platform=plat)

    proj_id = _new_id("vid")
    project = _clean_obj({
        "id": proj_id,
        "title": stage1["title"],
        "source_mode": sm,
        "platform": plat,
        "platform_specs": list(pmeta["platform_specs"]),
        "hook_pacing_cue": pmeta["hook_pacing_cue"],
        "orientation_hint": pmeta["orientation_hint"],
        "product": prod["name"],
        "duration_sec": d_sec,
        "style": style_id,
        "format_preset": eff_format_preset,
        "grounding_receipt": stage1.get("grounding_receipt"),
        "copy_source": stage1.get("copy_source"),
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


def advance_video_stage(root: Path, project_id: str, stage: str | int, payload: dict | None = None, use_ai: bool = True,
                        ai_caller=None, checker=None) -> dict:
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
    plat = _normalize_platform(data.get("platform") or proj.get("platform") or "meta")
    if data.get("platform"):
        pmeta = VIDEO_PLATFORM_META[plat]
        proj["platform"] = plat
        proj["platform_specs"] = list(pmeta["platform_specs"])
        proj["hook_pacing_cue"] = pmeta["hook_pacing_cue"]
        proj["orientation_hint"] = pmeta["orientation_hint"]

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
                platform=plat,
                format_preset=proj.get("format_preset"),
                use_ai=use_ai,
                ai_caller=ai_caller,
                checker=checker,
            )
            proj["grounding_receipt"] = s1.get("grounding_receipt")
            proj["copy_source"] = s1.get("copy_source")
        else:
            grounding, rag_res = _get_grounding_and_rag(root, f"video script {prod.get('name')}", product=prod.get("name"))
            if data.get("title"):
                s1["title"] = _clean_text(data["title"])
                proj["title"] = s1["title"]
            if data.get("duration_sec"):
                d_sec = _normalize_duration(data["duration_sec"])
                s1["duration_sec"] = d_sec
                proj["duration_sec"] = d_sec
            if "spoken_script" in data:
                cleaned_spoken = _clean_text_unit(data["spoken_script"], grounding)
                s1["spoken_script"] = cleaned_spoken
                s1["word_count"] = len(re.findall(r"\S+", s1["spoken_script"]))
            if isinstance(data.get("beat_outline"), dict):
                s1["beat_outline"] = _clean_obj(data["beat_outline"])
            elif "spoken_script" in data:
                lines = [ln.strip() for ln in s1["spoken_script"].splitlines() if ln.strip()]
                if lines:
                    s1["beat_outline"] = {
                        "Hook": lines[0],
                        "Setup": lines[1] if len(lines) > 1 else lines[0],
                        "Demo": lines[2] if len(lines) > 2 else lines[-1],
                        "Turn": lines[3] if len(lines) > 3 else lines[-1],
                        "CTA": lines[-1],
                    }
            _, receipt = _clean_and_receipt(
                [s1.get("spoken_script") or ""],
                grounding,
                rag_res,
                baseline_used=prod.get("name") or "",
            )
            s1["grounding_receipt"] = receipt
            proj["grounding_receipt"] = receipt
        stages["script"] = s1
        stages["character_sheets"] = _build_stage4_character_sheets(
            root, ctx, prod, (stages.get("avatar") or {}).get("selected_avatar") or {}, proj["style"], s1
        )
        stages["storyboard"] = _slice_5s_storyboard(proj["duration_sec"], s1, prod, proj["style"], stages["character_sheets"], platform=plat)
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"], platform=plat)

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
        stages["storyboard"] = _slice_5s_storyboard(proj["duration_sec"], stages["script"], prod, proj["style"], stages["character_sheets"], platform=plat)
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"], platform=plat)

    elif stage_name == "style":
        req_fp = data.get("format_preset")
        req_st = data.get("style") or data.get("selected_style")
        if req_fp:
            eff_fp, st_id = _resolve_video_format_and_style(req_fp, req_st)
        else:
            st_id = str(req_st or proj.get("style") or "ugc").strip().lower()
            if st_id not in VIDEO_STYLE_PRESETS:
                raise ValueError(f"Unknown video style '{st_id}'")
            eff_fp = _STYLE_TO_FORMAT_PRESET.get(st_id, "realistic_ugc")
        proj["style"] = st_id
        proj["format_preset"] = eff_fp
        stages["style"] = {"selected_style": st_id, "format_preset": eff_fp, "preset": VIDEO_STYLE_PRESETS[st_id]}
        av_obj = (stages.get("avatar") or {}).get("selected_avatar") or {}
        stages["character_sheets"] = _build_stage4_character_sheets(root, ctx, prod, av_obj, st_id, stages["script"])
        stages["storyboard"] = _slice_5s_storyboard(proj["duration_sec"], stages["script"], prod, st_id, stages["character_sheets"], platform=plat)
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, st_id, stages["character_sheets"], stages["storyboard"], platform=plat)

    elif stage_name == "character_sheets":
        if isinstance(data.get("character_sheets"), list) and not data.get("regenerate"):
            stages["character_sheets"] = _clean_obj(data["character_sheets"])
        else:
            av_obj = (stages.get("avatar") or {}).get("selected_avatar") or {}
            stages["character_sheets"] = _build_stage4_character_sheets(root, ctx, prod, av_obj, proj["style"], stages["script"])
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"], platform=plat)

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
            stages["storyboard"] = _slice_5s_storyboard(d_sec, stages["script"], prod, proj["style"], stages["character_sheets"], platform=plat)
        stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"], platform=plat)

    elif stage_name == "prompts_and_render":
        if data.get("regenerate") or not stages.get("prompts_and_render"):
            stages["prompts_and_render"] = _compile_stage6_prompts(ctx, prod, proj["style"], stages["character_sheets"], stages["storyboard"], platform=plat)
        elif isinstance(data.get("per_beat"), list):
            p6 = dict(stages.get("prompts_and_render") or {})
            p6["per_beat"] = _clean_obj(data["per_beat"])
            stages["prompts_and_render"] = p6

    proj["current_stage"] = max(int(proj.get("current_stage") or 1), stage_num)
    completed = sorted(set([*(proj.get("completed_stages") or []), *range(1, stage_num + 1)]))
    proj["completed_stages"] = completed
    return _save_video_project(root, proj)


def generate_hook_pack(
    root: Path,
    *,
    product: str | None = None,
    avatar: str | None = None,
    angle: str = "",
    count: int = 12,
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
) -> dict:
    """Generate opening hooks across visual, voiceover, UGC, and pattern-interrupt tactics. AI writes them, the Brand
    Brain checks them, and the template below is the labelled fallback."""
    root = Path(root)
    target_count = max(1, min(24, int(count or 12)))
    ctx = brand_brain.compile_context(root, "video")
    prod = _pick_product(ctx, product)
    av = _pick_avatar(ctx, avatar)
    grounding, rag_res = _get_grounding_and_rag(
        root,
        f"video hooks {prod['name']} {angle}",
        product=prod["name"],
        avatar=av["name"],
    )
    mats = _grounding_materials(grounding, prod, av, angle)
    pname = mats["pname"]
    pain = mats["pains"][0]
    pain2 = mats["pains"][1 % len(mats["pains"])]
    quote = mats["quotes"][0] if mats["quotes"] else ""
    rebuttal = mats["rebuttals"][0]
    win_hook = mats["win_hooks"][0] if mats["win_hooks"] else ""
    win_hl = mats["win_headlines"][0] if mats["win_headlines"] else ""
    exp_note = mats["exp_notes"][0] if mats["exp_notes"] else ""
    ref_hook = _sanitize_for_grounding((mats["ref_scripts"][0].get("hook") if mats["ref_scripts"] else "") or "", grounding)

    templates_by_tactic: dict[str, list[tuple[str, str, str, str, str]]] = {
        "visual": [
            (
                "Product Demo",
                "Solution Aware",
                f"Watch {pname} handle {_short_phrase(pain, 6).lower()} in real time.",
                f"Macro close-up tracking shot on {pname} demonstrating {mats['features']} in natural daylight.",
                f"Real-time test: {pname}",
            ),
            (
                "Material Proof",
                "Product Aware",
                f"Side-by-side detail check on {pname}: notice the {_cut(mats['features'].lower(), 55)}.",
                f"45-degree tabletop shot comparing generic build against {pname} close-up.",
                f"{_short_phrase(mats['features'], 4)}",
            ),
            (
                "Sensory ASMR",
                "Unaware",
                f"Zero hype, just {_cut(mats['positioning'].lower(), 65)} in 5 seconds.",
                f"Real-time tactile motion on {pname} surface with crisp natural contact sound.",
                f"{pname} detail",
            ),
        ],
        "voiceover": [
            (
                "Curiosity",
                "Unaware",
                f"Most buyers miss why {_short_phrase(pain, 6).lower()} starts on day one.",
                f"Overhead flatlay revealing {pname} while calm narrator sets up the mechanism.",
                "Why it happens",
            ),
            (
                "Mechanism",
                "Solution Aware",
                f"Here is what {_cut(mats['features'].lower(), 60)} actually changes in daily use.",
                f"Clean cut from routine friction to {pname} cross-section or close-up in use.",
                f"Inside {pname}",
            ),
            (
                "Authority Proof",
                "Product Aware",
                win_hl or f"Why {pname} stays consistent: {_cut(rebuttal.lower(), 62)}.",
                f"Founder or specialist POV pointing directly to {pname} key build detail.",
                f"{_short_phrase(mats['benefit'], 5)}",
            ),
        ],
        "ugc": [
            (
                "Skeptic-to-Convert",
                "Problem Aware",
                ref_hook or f"I almost skipped {pname} after dealing with {_cut(pain.lower(), 55)}.",
                "iPhone handheld selfie in warm kitchen or desk light, natural skeptical eyebrow raise.",
                "Honest test",
            ),
            (
                "Buyer Quote",
                "Product Aware",
                _cut(quote, 96) if quote else f"Switched to {pname} and stopped worrying about {_cut(pain2.lower(), 48)}.",
                f"Creator holding {pname} casually in hand in lived-in room, warm daylight.",
                "Honest review",
            ),
            (
                "Identity Routine",
                "Problem Aware",
                f"For {mats['avatar_name'].replace('The ', '')}s done putting up with {_cut(pain.lower(), 52)}.",
                f"Creator mid-morning routine packing or using {pname} naturally.",
                f"Built for {mats['avatar_name'].replace('The ', '')}",
            ),
        ],
        "pattern_interrupt": [
            (
                "Negativity",
                "Problem Aware",
                win_hook or f"Stop buying replacements that fail on {_cut(pain.lower(), 52)}.",
                f"Unexpected close-up interrupt showing generic failure mode before cutting cleanly to {pname}.",
                "Wait, check this",
            ),
            (
                "Belief Flip",
                "Unaware",
                f"It is rarely user error when {_cut(pain.lower(), 52)} happens, check the seal and build.",
                f"Tight physical reveal of {pname} gasket/core build in bright window light.",
                "Check the build",
            ),
            (
                "Direct Proof Offer",
                "Most Aware",
                f"{exp_note or mats['benefit']}: {mats['offers'][0] if mats['offers'] else rebuttal}.",
                "Crisp product-in-hand framing with clean storefront offer pill.",
                f"{pname} offer",
            ),
        ],
    }

    tactic_plain = {
        "visual": "visual: the picture does the work in the first 2 seconds",
        "voiceover": "voiceover: a calm narrator line over product footage",
        "ugc": "ugc: a real person talking to camera",
        "pattern_interrupt": "pattern interrupt: something unexpected that breaks the scroll",
    }
    brief = "\n".join(p for p in [
        f"Write {target_count} opening hooks (the first 3 seconds) for video ads for {_clean_text(prod.get('name'))}.",
        f"The owner's focus: {angle}." if angle else "",
        "Hook slots, in order (tactic for each):",
        *[f"{i + 1}. {tactic_plain[HOOK_PACK_TACTICS[i % len(HOOK_PACK_TACTICS)]]}" for i in range(target_count)],
        "Each hook: the spoken line (max 15 words), what we see, the on-screen text (max 6 words), a short name for "
        "the hook type and the buyer stage it suits. Every hook must be a different idea.",
    ] if p)
    schema = ('{"hooks": [{"slot": 1, "tactic": "visual|voiceover|ugc|pattern_interrupt", "hook_archetype": "short name", '
              '"awareness_stage": "Unaware|Problem Aware|Solution Aware|Product Aware|Most Aware", "spoken_line": "...", '
              '"visual_cue": "...", "on_screen_text": "..."}]}  (one object per slot, in slot order)')
    copy_res = _write_creative_copy(
        root, job="video ad opening hooks", brief=brief, schema=schema, ctx=ctx, prod=prod, av=av, grounding=grounding,
        use_ai=use_ai, ai_caller=ai_caller, checker=checker,
    )
    ai_rows = _ai_rows(copy_res.get("data"), "hooks") if copy_res.get("ok") else []

    hooks_out: list[dict] = []
    all_lines: list[str] = []
    for idx in range(target_count):
        tactic = HOOK_PACK_TACTICS[idx % len(HOOK_PACK_TACTICS)]
        pool = templates_by_tactic[tactic]
        arch, stage, spoken_raw, visual_raw, overlay_raw = pool[(idx // len(HOOK_PACK_TACTICS)) % len(pool)]
        item_source = "template"
        row = ai_rows[idx] if idx < len(ai_rows) else None
        if row and _clean_text(row.get("spoken_line")):
            item_source = "ai"
            spoken_raw = _clean_text(row.get("spoken_line"))
            visual_raw = _clean_text(row.get("visual_cue")) or visual_raw
            overlay_raw = _clean_text(row.get("on_screen_text")) or overlay_raw
            arch = _clean_text(row.get("hook_archetype")) or arch
            ai_stage = _clean_text(row.get("awareness_stage"))
            stage = ai_stage if ai_stage in AWARENESS_STAGES else stage
        elif angle and idx < 4:
            spoken_raw = f"{spoken_raw} ({mats['focus']})"
        [spoken_c, visual_c, overlay_c], item_rcpt = _clean_and_receipt(
            [spoken_raw, visual_raw, overlay_raw],
            grounding,
            rag_res,
            baseline_used=win_hook or ref_hook or pname,
        )
        all_lines.append(spoken_c)
        hooks_out.append(_clean_obj({
            "id": f"hk_{idx + 1:02d}",
            "index": idx + 1,
            "tactic": tactic,
            "hook_archetype": arch,
            "awareness_stage": stage,
            "spoken_line": spoken_c,
            "visual_cue": visual_c,
            "on_screen_text": overlay_c,
            "copy_source": item_source,
            "grounding_source": ", ".join(item_rcpt["truth_sources"][:3]) or "brand_brain",
            "grounding_receipt": item_rcpt,
        }))

    _, pack_receipt = _clean_and_receipt(
        all_lines,
        grounding,
        rag_res,
        baseline_used=win_hook or ref_hook or pname,
    )
    n_ai = sum(1 for h_ in hooks_out if h_["copy_source"] == "ai")
    payload = _clean_obj({
        "ok": True,
        **_copy_label(copy_res, [f"{len(hooks_out) - n_ai} of {len(hooks_out)} hooks came from the fact-only template "
                                 "because the AI line was taken out or missing." if 0 < n_ai < len(hooks_out) else ""],
                      used_ai=n_ai > 0),
        "brand_name": mats["brand_name"],
        "product": pname,
        "avatar": av["name"],
        "angle": mats["focus"],
        "count": len(hooks_out),
        "tactics": list(HOOK_PACK_TACTICS),
        "hooks": hooks_out,
        "grounding_receipt": pack_receipt,
        "created_at": _now_iso(),
    })
    _write_json(_desk_dir(root) / "hook_pack.json", payload)
    return payload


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
    headlines = [_cut(str(h), 40) for h in hooks[:5]] or [_cut(str(proj.get("title") or "Video Ad"), 40)]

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
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
) -> dict:
    """Analyze a creator's style, match the best SKU from products-and-positioning.md, and write a custom script.

    The script, hooks and talking points are written by AI in the creator's voice and checked against the Brand Brain
    facts; the fact-only template is the labelled fallback."""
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
    benefit = _clean_text(matched_prod.get("core_benefit") or (ctx.get("usps") or [matched_prod.get("what_it_is") or pname])[0])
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
    # The words: AI writes them in the creator's voice; the lines above are the fact-only fallback.
    beat_times = (("Hook", f"0-3s Hook ({hook_speed})"), ("Setup", "3-10s Setup"), ("Demo", "10-22s Demo"),
                  ("Turn", "22-27s Turn"), ("CTA", "27-32s Soft CTA"))
    brief = "\n".join(p_ for p_ in [
        f"Write a script for a paid creator video about {pname}, for the creator {handle} on {plat}.",
        f"How this creator comes across: {hook_speed}; {humor_warmth}; {production_feel}.",
        f"Notes about the creator: {combined_notes[:300]}." if combined_notes else "",
        "Write it the way this creator would say it, not the way a brand would. About 30 seconds in five beats: Hook "
        "(about 3 seconds), Setup (about 7), Demo (about 12), Turn (an honest underclaim, about 5), CTA (a soft next "
        "step, about 5).",
        "Also write 3 different opening hook lines, and 3 talking points: what to show and say, in plain words, not a "
        "script.",
    ] if p_)
    schema = ('{"beats": {"Hook": "...", "Setup": "...", "Demo": "...", "Turn": "...", "CTA": "..."}, '
              '"hooks": ["...", "...", "..."], "talking_points": ["...", "...", "..."]}')
    copy_res = _write_creative_copy(
        root, job="paid creator video script", brief=brief, schema=schema, ctx=ctx, prod=matched_prod, av=av,
        use_ai=use_ai, ai_caller=ai_caller, checker=checker,
    )
    ai_used = script_from_ai = False
    if copy_res.get("ok"):
        data = copy_res.get("data") or {}
        beats = data.get("beats") if isinstance(data.get("beats"), dict) else {}
        lines = [(label, _clean_text(beats.get(key))) for key, label in beat_times]
        if all(line for _label, line in lines):
            ai_used = script_from_ai = True
            custom_script = "\n\n".join(f"[{label}] {line}" for label, line in lines)
        ai_hooks = [_clean_text(x) for x in (data.get("hooks") or []) if isinstance(x, str) and _clean_text(x)]
        if ai_hooks:
            ai_used = True
            custom_hooks = ai_hooks[:3]
        ai_points = [_clean_text(x) for x in (data.get("talking_points") or []) if isinstance(x, str) and _clean_text(x)]
        if ai_points:
            ai_used = True
            talking_points = [*ai_points[:3], talking_points[-1]]
    copy_label = _copy_label(
        copy_res,
        ["The AI script lost a beat to the Brand Brain check, so the script is the fact-only template; the hooks and "
         "talking points are AI." if ai_used and not script_from_ai else ""],
        used_ai=ai_used,
    )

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
        **copy_label,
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

def import_media_buyer_idea(root: Path, idea: dict, target: str = "auto", platform: str | None = None) -> dict:
    """Route a Media Buyer Next 20 Idea card into Video Pipeline, Static Studio, or Influencers."""
    root = Path(root)
    if not isinstance(idea, dict) or not idea:
        raise ValueError("Campaign idea payload is required")

    plat = _normalize_platform(platform or idea.get("platform") or "meta")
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
            platform=plat,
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
        use_ai=True,
        platform=plat,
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


# ================================================================== 5. GOOGLE AD COPY STUDIO

_GOOGLE_STOPWORDS = frozenset({
    "the", "and", "for", "with", "of", "to", "a", "an", "in", "on", "at", "or", "by", "from", "&",
})

_GOOGLE_GENERIC_WEAK_RE = re.compile(
    r"^(?:best\s+quality|shop\s+now|buy\s+now|order\s+now|great\s+products?|high\s+quality|click\s+here|learn\s+more|top\s+quality|best\s+price)$",
    re.I,
)

_GOOGLE_MATERIAL_TERMS: tuple[str, ...] = (
    "18k gold", "14k gold", "22k gold", "925 sterling silver", "sterling silver",
    "stainless steel", "stainless", "double-wall", "double wall", "borosilicate",
    "ceramic", "silicone", "organic cotton", "cotton", "linen", "leather",
    "brass", "copper", "titanium", "platinum", "glass", "bamboo", "gold", "silver",
)

_GOOGLE_COLOUR_TERMS: tuple[str, ...] = (
    "matte black", "rose gold", "cobalt blue", "cobalt", "navy blue", "sky blue",
    "emerald green", "oat canvas", "black", "white", "blue", "red", "green",
    "pink", "beige", "ivory", "brown", "grey", "gray", "clear", "silver", "gold",
)


def _google_copy_path(root: Path) -> Path:
    return _desk_dir(root) / "google_copy.json"


def _load_google_copy_state_raw(root: Path) -> dict:
    data = _read_json(_google_copy_path(root), {"packs": [], "latest_pack": None, "updated_at": None})
    if not isinstance(data, dict):
        return {"packs": [], "latest_pack": None, "updated_at": None}
    packs = data.get("packs") if isinstance(data.get("packs"), list) else []
    latest = data.get("latest_pack") if isinstance(data.get("latest_pack"), dict) else (packs[0] if packs else None)
    return {
        "packs": packs,
        "latest_pack": latest,
        "updated_at": data.get("updated_at"),
    }


def _save_google_copy_state_raw(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_google_copy_path(root), data)
    return data


def _coerce_str_list(val, *, split_commas: bool = False) -> list[str]:
    if val is None:
        return []
    raw_items: list[str] = []
    if isinstance(val, str):
        pat = r"[\r\n|,]+" if split_commas else r"[\r\n|]+"
        raw_items = re.split(pat, val)
    elif isinstance(val, (list, tuple)):
        for x in val:
            if isinstance(x, dict):
                raw_items.append(str(x.get("text") or x.get("keyword") or x.get("name") or ""))
            else:
                raw_items.append(str(x or ""))
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        cleaned = _clean_text(item)
        if not cleaned:
            continue
        k = cleaned.lower()
        if k not in seen:
            seen.add(k)
            out.append(cleaned)
    return out


def _fit_google_text(text: str, limit: int, *, fallback: str = "") -> str:
    """Strictly condense/trim text to <= limit chars at clean word boundaries without ellipsis."""
    lim = max(1, int(limit))
    s = _clean_text(text).strip(" ,;:-")
    if not s:
        s = _clean_text(fallback).strip(" ,;:-")
    if not s:
        return ""
    if len(s) <= lim:
        return s

    # 1. Idiomatic compacting
    compact = re.sub(r"\s+and\s+", " & ", s, flags=re.I)
    compact = re.sub(r"\s{2,}", " ", compact).strip(" ,;:-")
    if len(compact) <= lim:
        return compact

    # 2. If leading clause before delimiter fits cleanly and holds >= 45% of limit, prefer clean clause
    for sep in (". ", " - ", ": ", "; ", ", "):
        if sep in compact:
            head = compact.split(sep, 1)[0].strip(" ,;:-")
            if min(lim, max(8, int(lim * 0.45))) <= len(head) <= lim:
                return head

    # 3. Remove optional filler articles/possessives if helpful
    de_filled = re.sub(r"\b(?:your|the|very|really)\s+", "", compact, flags=re.I).strip(" ,;:-")
    if 6 <= len(de_filled) <= lim:
        return de_filled

    # 4. Strict word-boundary accumulation (never mid-word, never ellipsis)
    words = compact.split()
    kept: list[str] = []
    for w in words:
        cand = " ".join([*kept, w]).rstrip(",;:-")
        if len(cand) <= lim:
            kept.append(w)
        else:
            break

    while len(kept) > 1 and kept[-1].lower().strip(",;:-") in _GOOGLE_STOPWORDS:
        kept.pop()

    out = " ".join(kept).strip(" ,;:-")
    if out and len(out) <= lim:
        return out

    # 5. Absolute last resort: single first token > lim (split on hyphen/slash or slice token)
    tok = words[0] if words else compact
    if "-" in tok:
        segs = tok.split("-")
        acc: list[str] = []
        for seg in segs:
            cand = "-".join([*acc, seg])
            if len(cand) <= lim:
                acc.append(seg)
            else:
                break
        if acc:
            return "-".join(acc)[:lim]
    return tok[:lim].strip(" ,;:-")


def _fit_display_path(text: str, limit: int = 15, fallback: str = "shop") -> str:
    lim = max(1, int(limit))
    cleaned = _clean_text(text).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    if not slug:
        slug = re.sub(r"[^a-z0-9]+", "-", fallback.lower()).strip("-") or "shop"
    if len(slug) <= lim:
        return slug
    segs = [seg for seg in slug.split("-") if seg]
    kept: list[str] = []
    for seg in segs:
        cand = "-".join([*kept, seg])
        if len(cand) <= lim:
            kept.append(seg)
        else:
            break
    out = "-".join(kept).strip("-")
    if out:
        return out[:lim]
    return (segs[0][:lim] if segs else fallback[:lim]).strip("-") or "shop"


def _extract_banned_claim_tokens(guardrails: dict) -> list[str]:
    banned_phrases: list[str] = []
    for rule in [*(guardrails.get("banned") or [])]:
        s = _clean_text(rule)
        low = s.lower()
        if not s or "em dash" in low:
            continue
        m = re.match(r"^(?:never\s+(?:claim|say|use|promise)|avoid|do\s+not\s+(?:say|claim))\s*:?\s*(.+)$", s, re.I)
        body = (m.group(1) if m else s).strip().strip(".\"'")
        for part in re.split(r"\s+(?:or|,)\s+", body):
            p = part.strip().strip(".\"'")
            if 3 <= len(p) <= 45 and not any(w in p.lower() for w in ("brand", "copy", "em dash", "claim")):
                if p.lower() not in [x.lower() for x in banned_phrases]:
                    banned_phrases.append(p)
    return banned_phrases


def _sanitize_banned_claims(text: str, banned_phrases: list[str]) -> str:
    s = _clean_text(text)
    for phrase in banned_phrases:
        if re.search(rf"\b{re.escape(phrase)}\b", s, re.I):
            rep = "durable" if "unbreakable" in phrase.lower() else ("proven" if "miracle" in phrase.lower() else "")
            s = re.sub(rf"\b{re.escape(phrase)}\b", rep, s, flags=re.I)
    return re.sub(r"\s{2,}", " ", s).strip(" ,;:-")


def _google_jaccard_too_close(cand: str, existing: list[str], threshold: float = 0.72) -> bool:
    t_a = set(re.findall(r"[a-z0-9]{2,}", cand.lower()))
    if not t_a:
        return True
    for ex in existing:
        if ex.lower() == cand.lower():
            return True
        t_b = set(re.findall(r"[a-z0-9]{2,}", ex.lower()))
        if not t_b:
            continue
        jacc = len(t_a & t_b) / len(t_a | t_b)
        if jacc > threshold:
            return True
    return False


def _extract_domain_from_ctx(ctx: dict, brand_name: str) -> str:
    store_url = _clean_text(ctx.get("store_url") or "")
    if store_url:
        host = re.sub(r"^https?://", "", store_url.lower()).split("/")[0].strip()
        if host:
            return host.removeprefix("www.")
    slug = re.sub(r"[^a-z0-9]+", "-", brand_name.lower()).strip("-") or "brand"
    return f"{slug}.example"


def _read_google_desk_context(root: Path) -> dict:
    """Safely read Google Ads Desk inputs and outputs without requiring DuckDB."""
    out = {
        "imported_keywords": [],
        "imported_past_headlines": [],
        "imported_past_descriptions": [],
        "keyword_blueprint": None,
        "blueprint_keywords": [],
        "headline_audit": None,
        "creative_handoffs": [],
        "negative_highlights": [],
    }
    try:
        from core.engine import google_ads_desk

        kw_rows = google_ads_desk._read_csv_dicts(root / "inputs" / "google_ads" / "keywords.csv")
        out["imported_keywords"] = _coerce_str_list([r.get("keyword") or "" for r in kw_rows])

        ads_rows = google_ads_desk._read_csv_dicts(root / "inputs" / "google_ads" / "ads_assets.csv")
        hls: list[str] = []
        descs: list[str] = []
        for r in ads_rows:
            hls.extend(x for x in str(r.get("headlines") or "").split("|") if x.strip())
            descs.extend(x for x in str(r.get("descriptions") or "").split("|") if x.strip())
        out["imported_past_headlines"] = _coerce_str_list(hls)
        out["imported_past_descriptions"] = _coerce_str_list(descs)
    except Exception:
        pass

    bp = _read_json(root / "outputs" / "google_ads_desk" / "keyword_blueprint.json", None)
    if isinstance(bp, dict):
        out["keyword_blueprint"] = bp
        bp_kws: list[str] = []
        for tier_list in (bp.get("tiers") or {}).values():
            if isinstance(tier_list, list):
                for item in tier_list:
                    if isinstance(item, dict) and item.get("keyword"):
                        bp_kws.append(str(item["keyword"]))
        out["blueprint_keywords"] = _coerce_str_list(bp_kws)

    ha = _read_json(root / "outputs" / "google_ads_desk" / "headline_audit.json", None)
    if isinstance(ha, dict):
        out["headline_audit"] = ha

    handoff_data = _read_json(root / "outputs" / "google_ads_desk" / "creative_handoff.json", {})
    if isinstance(handoff_data, dict) and isinstance(handoff_data.get("handoffs"), list):
        out["creative_handoffs"] = handoff_data["handoffs"]

    neg_data = _read_json(root / "outputs" / "google_ads_desk" / "negative_keywords.json", {})
    if isinstance(neg_data, dict) and isinstance(neg_data.get("items"), list):
        out["negative_highlights"] = neg_data["items"][:20]

    return out


def _compute_google_asset_velocity(root: Path, packs: list[dict]) -> dict:
    st_data = _load_static_state(root)
    static_items = st_data.get("items") or []
    static_google = sum(1 for it in static_items if str(it.get("platform") or "meta").lower() in ("google", "both"))
    static_meta = sum(1 for it in static_items if str(it.get("platform") or "meta").lower() in ("meta", "both"))

    vid_projects = list_video_projects(root)
    video_google = sum(1 for vp in vid_projects if str(vp.get("platform") or "meta").lower() in ("google", "both"))
    video_meta = sum(1 for vp in vid_projects if str(vp.get("platform") or "meta").lower() in ("meta", "both"))

    return {
        "static_google_count": static_google,
        "static_meta_count": static_meta,
        "static_total_count": len(static_items),
        "static_target": 15,
        "static_ready": static_google >= 15,
        "video_google_count": video_google,
        "video_meta_count": video_meta,
        "video_total_count": len(vid_projects),
        "video_target": 5,
        "video_ready": video_google >= 5,
        "copy_packs_count": len(packs),
        "pmax_targets": {"images": 15, "videos": 5},
    }


def get_google_copy_state(root: Path) -> dict:
    """Return Google Ad Copy Studio state: saved packs, Brand Brain, Google Desk context & PMax velocity."""
    root = Path(root)
    ctx = brand_brain.compile_context(root, "general", max_chars=6000)
    gl = brand_brain.parse_brand_guidelines(root)
    comp_data = brand_brain.parse_competitors(root)
    stored = _load_google_copy_state_raw(root)
    gdesk = _read_google_desk_context(root)
    packs = stored.get("packs") or []
    brand_name = _clean_text(ctx.get("brand_name") or root.name)
    active_kws = _coerce_str_list([*(gdesk["imported_keywords"]), *(gdesk["blueprint_keywords"])])

    return _clean_obj({
        "brand_name": brand_name,
        "business_name": _fit_google_text(brand_name, 25, fallback="Official Store"),
        "domain": _extract_domain_from_ctx(ctx, brand_name),
        "store_url": _clean_text(ctx.get("store_url") or ""),
        "category": _clean_text(gl.get("category") or "D2C ecommerce"),
        "brain_hash": ctx.get("brain_hash") or "",
        "voice": ctx.get("voice") or {},
        "usps": ctx.get("usps") or [],
        "key_phrases": ctx.get("key_phrases") or [],
        "guardrails": _brand_guardrails_split(ctx),
        "products": (ctx.get("products") or {}).get("catalog") or [],
        "hero_product": _clean_text(ctx.get("hero_product") or ""),
        "price_range": _clean_text((ctx.get("products") or {}).get("price_range") or ""),
        "avatars": ctx.get("avatars") or [],
        "competitors": comp_data.get("landscape") or [],
        "active_keywords": active_kws,
        "imported_keywords": gdesk["imported_keywords"],
        "blueprint_keywords": gdesk["blueprint_keywords"],
        "keyword_blueprint": gdesk["keyword_blueprint"],
        "imported_past_headlines": gdesk["imported_past_headlines"],
        "imported_past_descriptions": gdesk["imported_past_descriptions"],
        "headline_audit": gdesk["headline_audit"],
        "creative_handoffs": gdesk["creative_handoffs"],
        "negative_highlights": gdesk["negative_highlights"],
        "asset_velocity": _compute_google_asset_velocity(root, packs),
        "packs": packs,
        "latest_pack": stored.get("latest_pack"),
        "updated_at": stored.get("updated_at"),
    })


def _build_shopping_titles(root: Path, prod: dict, brand_name: str, category: str) -> list[str]:
    """Build 3 front-loaded <=150-char Merchant Center titles (Product Type -> Material -> Colour -> Size -> Feature -> Brand)."""
    pname = _clean_text(prod.get("name") or "Product")
    what = _clean_text(prod.get("what_it_is") or "")
    feats = _clean_text(prod.get("key_features") or "")
    benefit = _clean_text(prod.get("core_benefit") or "")
    assets = _match_assets_for_product(root, pname)
    asset_names = " ".join(str(a.get("name") or "") for a in assets[:4])
    combined = " ".join([pname, what, feats, benefit, category, asset_names])
    low = combined.lower()

    material = ""
    for m in _GOOGLE_MATERIAL_TERMS:
        if re.search(rf"\b{re.escape(m)}\b", low):
            material = m.title() if len(m) > 3 else m.upper()
            break

    colour = ""
    for c in _GOOGLE_COLOUR_TERMS:
        if re.search(rf"\b{re.escape(c)}\b", low) and c.lower() != material.lower():
            colour = c.title()
            break

    size_fit = ""
    m_sz = re.search(r"\b(\d+(?:\.\d+)?\s*(?:ml|l|oz|kg|g|mm|cm|inch|in)\b|pack\s+of\s+\d+|set\s+of\s+\d+)\b", combined, re.I)
    if m_sz:
        size_fit = m_sz.group(1).strip()

    # Core Product Type stripped of brand/material/colour/size redundancy
    ptype_raw = pname
    for tok in (brand_name, material, colour, size_fit):
        if tok:
            ptype_raw = re.sub(rf"(?i)\b{re.escape(tok)}\b", " ", ptype_raw)
    for btok in re.findall(r"[a-z0-9]{3,}", brand_name.lower()):
        if btok not in ("the", "and", "for", "craft", "studio", "shop", "store"):
            ptype_raw = re.sub(rf"(?i)\b{re.escape(btok)}\b", " ", ptype_raw)
    ptype_words = [w for w in re.sub(r"\s+", " ", ptype_raw).strip(" -|").split() if len(w) > 1]
    product_type = " ".join(ptype_words[-3:]) if ptype_words else pname

    feat_parts = [_clean_text(x) for x in re.split(r"[,;|]+", feats) if _clean_text(x)]
    feat_1 = feat_parts[0] if feat_parts else _short_phrase(benefit, 5)
    feat_2 = feat_parts[1] if len(feat_parts) > 1 else _short_phrase(benefit, 5)

    def _assemble(segs: list[str]) -> str:
        chosen: list[str] = []
        seen_w: set[str] = set()
        for seg in segs:
            s = _clean_text(seg)
            if not s:
                continue
            w_toks = [t.lower() for t in re.findall(r"[a-z0-9]+", s)]
            if w_toks and all(t in seen_w for t in w_toks):
                continue
            chosen.append(s)
            seen_w.update(w_toks)
        joined = re.sub(r"\s{2,}", " ", " ".join(chosen)).strip(" -|,")
        return _fit_google_text(joined, 150, fallback=pname)

    # Variant 1: Product Type -> Material -> Colour -> Fit/Size -> Key Feature -> Brand
    t1 = _assemble([product_type, material, colour, size_fit, feat_1, f"by {brand_name}" if brand_name else ""])
    # Variant 2: Product Type -> Key Feature -> Material -> Size/Fit -> Colour -> Brand
    t2 = _assemble([product_type, feat_1, material, size_fit, colour, feat_2, brand_name])
    # Variant 3: Material + Colour + Product Type -> Size/Fit -> Benefit -> Brand
    t3 = _assemble([material, colour, product_type, size_fit, feat_2 or feat_1, _short_phrase(benefit, 6), brand_name])

    variants: list[str] = []
    for cand in (t1, t2, t3):
        if cand and cand not in variants:
            variants.append(cand)
    while len(variants) < 3:
        extra = _assemble([product_type, feat_1, material or category, brand_name, f"Direct ({len(variants) + 1})"])
        variants.append(extra if extra not in variants else _fit_google_text(f"{pname} {brand_name} Edition {len(variants) + 1}", 150))
    return variants[:3]


_GOOGLE_TYPE_PLAIN: dict[str, str] = {
    "rsa_search": "a Responsive Search Ad for people searching to buy",
    "pmax_asset_group": "a Performance Max asset group (text shown across Search, YouTube, Display and Discover)",
    "brand_defense": "a Responsive Search Ad for people searching the brand's own name; make it clear this is the official store",
    "competitor_comparison": "a Responsive Search Ad for people comparing the brand with a competitor; compare only with facts given",
}
_GOOGLE_TIER_PLAIN: dict[str, str] = {
    "tier1_transactional": "ready to buy",
    "tier2_comparison": "comparing options",
    "tier3_problem_aware": "has the problem but is not looking at products yet",
    "tier4_competitor": "searching for a competitor",
    "brand_defense": "searching for the brand",
}


def _write_google_copy(
    root: Path,
    *,
    ctx: dict,
    prod: dict,
    av: dict,
    campaign_type: str,
    intent_tier: str,
    keywords: list[str],
    angle: str,
    comp_primary: str,
    past_headlines: list[str],
    past_insights: dict,
    desc_count: int,
    use_ai: bool,
    ai_caller=None,
    checker=None,
) -> dict:
    """AI writes the Google Ads text assets; the Brand Brain checks them. Google's character limits are enforced
    afterwards by the pack builder (cut at a word break, and said so)."""
    if not use_ai:
        return {"ok": False, "error": "AI writing was switched off for this run"}
    try:
        grounding = brand_grounding.build_grounding_packet(root, product_name=prod.get("name"), avatar_name=av.get("name"))
    except Exception:
        grounding = {}
    problems = [
        f"over the limit: {'; '.join(past_insights.get('over_limit') or [])}" if past_insights.get("over_limit") else "",
        f"too generic: {'; '.join(past_insights.get('generic_weak') or [])}" if past_insights.get("generic_weak") else "",
        f"missing angles: {', '.join(past_insights.get('missing_angles') or [])}" if past_insights.get("missing_angles") else "",
    ]
    brief = "\n".join(p for p in [
        f"Write Google Ads copy for {_clean_text(prod.get('name'))}: {_GOOGLE_TYPE_PLAIN.get(campaign_type, campaign_type)}.",
        f"The searcher is {_GOOGLE_TIER_PLAIN.get(intent_tier, 'ready to buy')}.",
        f"Competitor to compare with: {comp_primary}." if campaign_type == "competitor_comparison" else "",
        f"Keywords to work in naturally: {', '.join(keywords[:8])}." if keywords else "",
        f"The owner's angle: {angle}." if angle else "",
        (f"Past headlines to beat (do not reuse them): {'; '.join(past_headlines[:10])}. Problems found: "
         f"{'; '.join(p for p in problems if p) or 'none recorded'}.") if past_headlines else "",
        "Google's hard limits, counting every letter and space: headline 30, long headline 90, description 90, "
        "sitelink title 25, sitelink lines 35, callout 25. Lines over a limit get cut, so write inside it.",
        f"Write 15 headlines (each a different idea; at least 3 hold a keyword; at least 2 name the product; pin at "
        f"most one headline each to H1, H2 and H3), 5 long headlines, {desc_count} descriptions, 4 sitelinks and 4 "
        "callouts. No exclamation marks. No filler like Best Quality or Buy Now.",
    ] if p)
    schema = (
        '{"headlines": [{"text": "max 30 characters", "angle": "Keyword|Product|Benefit|Proof|Offer|CTA|Comparison|'
        'Objection|Brand|Audience", "pin": "H1|H2|H3|none"}], '
        '"long_headlines": [{"text": "max 90 characters", "angle": "..."}], '
        '"descriptions": [{"text": "max 90 characters", "angle": "...", "pin": "D1|D2|none"}], '
        '"sitelinks": [{"title": "max 25", "desc1": "max 35", "desc2": "max 35", '
        '"page": "product|other_product|reviews|compare|collection|returns|contact"}], '
        '"callouts": ["max 25 characters"]}'
    )
    return _write_creative_copy(
        root, job="Google Ads text assets", brief=brief, schema=schema, ctx=ctx, prod=prod, av=av,
        grounding=grounding, extra_facts={"search_keywords": keywords[:8], "competitor": comp_primary},
        use_ai=use_ai, ai_caller=ai_caller, checker=checker,
    )


def _google_ai_line(raw, pins: tuple[str, ...]) -> tuple[str, str, str]:
    """(text, angle, pin) from an AI row; older replies send plain strings."""
    if isinstance(raw, dict):
        pin = str(raw.get("pin") or "").strip().upper()
        return _clean_text(raw.get("text")), _clean_text(raw.get("angle")) or "AI", pin if pin in pins else "Unpinned"
    return _clean_text(raw), "AI", "Unpinned"


def _validate_google_copy_pack(pack: dict, expected_desc_count: int) -> dict:
    violations: list[str] = []
    if len(pack.get("headlines") or []) != 15:
        violations.append(f"Expected 15 headlines, got {len(pack.get('headlines') or [])}")
    for i, h in enumerate(pack.get("headlines") or [], start=1):
        txt = str(h.get("text") or "")
        if not txt or len(txt) > 30:
            violations.append(f"Headline {i} length {len(txt)} > 30")
    if len(pack.get("long_headlines") or []) != 5:
        violations.append(f"Expected 5 long_headlines, got {len(pack.get('long_headlines') or [])}")
    for i, lh in enumerate(pack.get("long_headlines") or [], start=1):
        txt = str(lh.get("text") or "")
        if not txt or len(txt) > 90:
            violations.append(f"Long headline {i} length {len(txt)} > 90")
    if len(pack.get("descriptions") or []) != expected_desc_count:
        violations.append(f"Expected {expected_desc_count} descriptions, got {len(pack.get('descriptions') or [])}")
    for i, d in enumerate(pack.get("descriptions") or [], start=1):
        txt = str(d.get("text") or "")
        if not txt or len(txt) > 90:
            violations.append(f"Description {i} length {len(txt)} > 90")
    dp = pack.get("display_paths") or {}
    for pk in ("path1", "path2"):
        pv = str(dp.get(pk) or "")
        if not pv or len(pv) > 15:
            violations.append(f"Display {pk} length {len(pv)} > 15")
    if len(pack.get("sitelinks") or []) != 4:
        violations.append(f"Expected 4 sitelinks, got {len(pack.get('sitelinks') or [])}")
    for i, sl in enumerate(pack.get("sitelinks") or [], start=1):
        if not sl.get("title") or len(sl["title"]) > 25:
            violations.append(f"Sitelink {i} title length > 25")
        if not sl.get("desc1") or len(sl["desc1"]) > 35:
            violations.append(f"Sitelink {i} desc1 length > 35")
        if not sl.get("desc2") or len(sl["desc2"]) > 35:
            violations.append(f"Sitelink {i} desc2 length > 35")
    if len(pack.get("callouts") or []) != 4:
        violations.append(f"Expected 4 callouts, got {len(pack.get('callouts') or [])}")
    for i, c in enumerate(pack.get("callouts") or [], start=1):
        if not c or len(c) > 25:
            violations.append(f"Callout {i} length > 25")
    bname = str(pack.get("business_name") or "")
    if not bname or len(bname) > 25:
        violations.append(f"business_name length {len(bname)} > 25")
    if len(pack.get("shopping_titles") or []) != 3:
        violations.append(f"Expected 3 shopping_titles, got {len(pack.get('shopping_titles') or [])}")
    for i, st in enumerate(pack.get("shopping_titles") or [], start=1):
        if not st or len(st) > 150:
            violations.append(f"Shopping title {i} length > 150")

    em_count = json.dumps(pack, ensure_ascii=False, default=str).count(EM_DASH)
    if em_count:
        violations.append(f"Found {em_count} em dash(es)")
    return {
        "all_within_limits": len(violations) == 0 and em_count == 0,
        "em_dashes": em_count,
        "violations": violations,
    }


def generate_google_copy_pack(
    root: Path,
    product: str | None = None,
    campaign_type: str = "rsa_search",
    intent_tier: str = "tier1_transactional",
    keywords: list[str] | str | None = None,
    past_headlines: list[str] | str | None = None,
    angle: str = "",
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
) -> dict:
    """Generate a strictly limit-validated Google Ads Copy Pack.

    The owner's copywriting model writes the lines and the Brand Brain checks them (facts and voice only). Google's
    character limits are platform rules, enforced after the AI writes: long lines are cut at a word break and the
    pack says so in copy_notes. The fact-only template fills gaps and is the whole pack when no model answers."""
    root = Path(root)
    raw_type = str(campaign_type or "rsa_search").strip().lower().replace("-", "_").replace(" ", "_")
    type_aliases = {
        "rsa": "rsa_search",
        "search": "rsa_search",
        "rsa_search": "rsa_search",
        "pmax": "pmax_asset_group",
        "performance_max": "pmax_asset_group",
        "pmax_asset_group": "pmax_asset_group",
        "brand": "brand_defense",
        "brand_defense": "brand_defense",
        "competitor": "competitor_comparison",
        "comparison": "competitor_comparison",
        "competitor_comparison": "competitor_comparison",
    }
    norm_type = type_aliases.get(raw_type, raw_type)
    if norm_type not in GOOGLE_CAMPAIGN_TYPES:
        raise ValueError(f"Unsupported campaign_type '{campaign_type}'. Choose one of: {', '.join(GOOGLE_CAMPAIGN_TYPES)}")

    norm_tier = str(intent_tier or "tier1_transactional").strip().lower()
    if norm_tier not in ("tier1_transactional", "tier2_comparison", "tier3_problem_aware", "tier4_competitor", "brand_defense"):
        norm_tier = "tier1_transactional"

    ctx = brand_brain.compile_context(root, "general", max_chars=6000)
    gl = brand_brain.parse_brand_guidelines(root)
    comp_data = brand_brain.parse_competitors(root)
    brand_name = _clean_text(ctx.get("brand_name") or root.name)
    category = _clean_text(gl.get("category") or "D2C essentials")
    domain = _extract_domain_from_ctx(ctx, brand_name)
    guardrails = _brand_guardrails_split(ctx)
    banned_claims = _extract_banned_claim_tokens(guardrails)

    prod = _pick_product(ctx, product)
    av = _pick_avatar(ctx)
    gdesk = _read_google_desk_context(root)

    pname = _clean_text(prod.get("name") or ctx.get("hero_product") or brand_name)
    pprice = _clean_text(prod.get("price") or "")
    pwhat = _clean_text(prod.get("what_it_is") or pname)
    pfeats_raw = _clean_text(prod.get("key_features") or "")
    pbenefit = _clean_text(prod.get("core_benefit") or (ctx.get("usps") or [pwhat])[0])
    pangle_base = _clean_text(prod.get("positioning_angle") or pbenefit)
    eff_angle = _clean_text(angle) or pangle_base

    usps = [_clean_text(u) for u in (ctx.get("usps") or []) if _clean_text(u)]
    phrases = [_clean_text(p) for p in (ctx.get("key_phrases") or []) if _clean_text(p)]
    pains = [_clean_text(p) for p in (av.get("pain_points") or []) if _clean_text(p)]
    quotes = [_clean_text(q).strip('"') for q in (av.get("quotes") or []) if _clean_text(q)]
    objections = av.get("objections") or []
    # Only a policy the Brand Brain states; with none, the line falls back to a product fact, never an invented promise.
    policy_line = _clean_text(objections[0].get("rebuttal") if objections and isinstance(objections[0], dict) else "")
    rebuttal = policy_line or pbenefit

    comp_rows = comp_data.get("landscape") or []
    comp_names = [
        _clean_text(r.get("Competitor") or r.get("Brand / listing") or r.get("Brand") or "")
        for r in comp_rows if isinstance(r, dict)
    ]
    comp_names = [c for c in comp_names if c]
    comp_primary = comp_names[0] if comp_names else "Generic Alternatives"

    # Keywords resolution
    kw_list = _coerce_str_list(keywords, split_commas=True)
    if not kw_list:
        bp = gdesk.get("keyword_blueprint") or {}
        tiers_map = bp.get("tiers") if isinstance(bp, dict) else {}
        if isinstance(tiers_map, dict):
            tier_kws = tiers_map.get(norm_tier) or []
            kw_list = _coerce_str_list([k.get("keyword") for k in tier_kws if isinstance(k, dict)])
        if not kw_list:
            kw_list = list(gdesk.get("imported_keywords") or [])[:8]
        if not kw_list:
            kw_list = list(gdesk.get("blueprint_keywords") or [])[:8]
    if not kw_list:
        kw_list = [f"buy {pname.lower()}", f"{pname.lower()} online", f"{brand_name.lower()} {category.lower()}"]

    # Past-headline audit integration
    past_hl_list = _coerce_str_list(past_headlines, split_commas=False)
    if not past_hl_list:
        past_hl_list = list(gdesk.get("imported_past_headlines") or [])

    past_insights: dict = {
        "analyzed": False,
        "past_count": 0,
        "over_limit_count": 0,
        "over_limit": [],
        "generic_weak": [],
        "missing_angles": [],
        "duplicates_count": 0,
        "keyword_inclusion_pct": None,
        "recommendations": [],
        "score": None,
        "upgrade_rationale": [],
    }
    if past_hl_list:
        try:
            from core.engine import google_ads_desk

            audit = google_ads_desk.analyze_past_headlines(
                root,
                headlines=past_hl_list,
                descriptions=gdesk.get("imported_past_descriptions") or None,
                bidding_keywords=kw_list,
            )
            over_list = [h["text"] for h in (audit.get("headlines") or []) if h.get("over_limit")]
            weak_list = list(audit.get("generic_weak") or [])
            missing_list = list(audit.get("missing_angles") or [])
            dup_cnt = len(audit.get("duplicates") or [])
            rationale: list[str] = []
            if over_list:
                rationale.append(f"Condensed {len(over_list)} over-limit past headline(s) cleanly under 30 chars at word boundaries.")
            if weak_list:
                rationale.append(f"Replaced {len(weak_list)} generic line(s) ({', '.join(weak_list[:3])}) with specs and facts from the Brand Brain.")
            if missing_list:
                rationale.append(f"Added dedicated RSA coverage for missing angle(s): {', '.join(missing_list)}.")
            if dup_cnt:
                rationale.append(f"Eliminated {dup_cnt} near-duplicate headline overlap(s) so Google RSA rotation tests distinct hooks.")
            if (audit.get("keyword_inclusion_pct") or 0) < 60:
                rationale.append(f"Boosted target keyword inclusion from {audit.get('keyword_inclusion_pct', 0)}% across H1/H2 and descriptions.")
            if not rationale:
                rationale.append("Refreshed past RSA structure with full 15-headline angle rotation and zero em dashes.")

            past_insights = {
                "analyzed": True,
                "source": audit.get("source"),
                "score": audit.get("score"),
                "past_count": audit.get("headlines_count", len(past_hl_list)),
                "over_limit_count": audit.get("over_limit_headlines", 0),
                "over_limit": over_list,
                "generic_weak": weak_list,
                "missing_angles": missing_list,
                "duplicates_count": dup_cnt,
                "keyword_inclusion_pct": audit.get("keyword_inclusion_pct"),
                "recommendations": list(audit.get("recommendations") or []),
                "upgrade_rationale": rationale,
            }
        except Exception:
            over_fb = [h for h in past_hl_list if len(h) > 30]
            past_insights = {
                "analyzed": True,
                "source": "inline_check",
                "score": None,
                "past_count": len(past_hl_list),
                "over_limit_count": len(over_fb),
                "over_limit": over_fb,
                "generic_weak": [h for h in past_hl_list if _GOOGLE_GENERIC_WEAK_RE.match(h)],
                "missing_angles": [],
                "duplicates_count": 0,
                "keyword_inclusion_pct": None,
                "recommendations": [],
                "upgrade_rationale": ["Audited supplied past headlines and rebuilt all 15 headlines cleanly under 30 chars."],
            }

    # Extract concise tokens for natural <=30 headlines
    brand_short = _fit_google_text(brand_name, 14, fallback="Brand")
    prod_no_brand = re.sub(rf"(?i)\b{re.escape(brand_short)}\b", " ", pname).strip()
    prod_words = [w for w in prod_no_brand.split() if w]
    prod_short = _fit_google_text(" ".join(prod_words) if prod_words else pname, 20, fallback=pname[:20])
    comp_short = _fit_google_text(comp_primary, 14, fallback="Rivals")
    kw1 = _fit_google_text(kw_list[0].title() if kw_list[0].islower() else kw_list[0], 28, fallback=prod_short)
    kw2 = _fit_google_text((kw_list[1].title() if kw_list[1].islower() else kw_list[1]) if len(kw_list) > 1 else f"Shop {prod_short}", 28)

    spec_chunks = [_clean_text(x) for x in re.split(r"[,;|]+", f"{pfeats_raw}, {', '.join(usps[:3])}") if _clean_text(x)]
    spec_1 = _fit_google_text(spec_chunks[0] if spec_chunks else pbenefit, 28, fallback=pbenefit)
    spec_2 = _fit_google_text(spec_chunks[1] if len(spec_chunks) > 1 else pwhat, 28, fallback=prod_short)
    spec_3 = _fit_google_text(spec_chunks[2] if len(spec_chunks) > 2 else pangle_base, 28, fallback=pbenefit)

    proof_line = quotes[0] if quotes else ""
    proof_match = re.search(r"([A-Za-z0-9 ,'-]{8,30})", proof_line)
    proof_short = _fit_google_text(proof_match.group(1) if proof_match else pwhat, 28, fallback=prod_short)
    rebuttal_short = _fit_google_text(rebuttal, 28, fallback=_fit_google_text(pbenefit, 28))
    pain_short = _fit_google_text(pains[0] if pains else "Stop Settling For Less", 28, fallback="Zero Daily Friction")
    price_hl = _fit_google_text(f"{prod_short} From {pprice}" if pprice else f"{brand_short} Direct Pricing", 28)
    phrase_1 = _fit_google_text(phrases[0] if phrases else pangle_base, 28, fallback=pbenefit)
    phrase_2 = _fit_google_text(phrases[1] if len(phrases) > 1 else pbenefit, 28, fallback=spec_1)
    angle_short = _fit_google_text(eff_angle, 28, fallback=pbenefit)

    # Candidate headline pools per campaign_type -> (text, angle, pin)
    if norm_type == "brand_defense":
        raw_hl_pool = [
            (f"{brand_short} Official Store", "Brand", "H1"),
            (f"Official {pname}", "Brand", "H1"),
            (kw1, "Keyword Match", "Unpinned"),
            (f"{brand_short} {prod_short}", "Brand", "H2"),
            (spec_1, "Material/Spec", "H2"),
            (f"Shop {brand_short} Collection", "CTA", "H3"),
            (price_hl, "Offer", "Unpinned"),
            (rebuttal_short, "Proof", "Unpinned"),
            (spec_2, "Material/Spec", "Unpinned"),
            (phrase_1, "Brand", "Unpinned"),
            (_fit_google_text(pwhat, 30), "Product", "Unpinned"),
            (proof_short, "Proof", "Unpinned"),
            (f"{brand_short} {category[:18].title()}", "Brand", "Unpinned"),
            (spec_3, "Benefit", "Unpinned"),
            (f"Explore {prod_short} Specs", "CTA", "Unpinned"),
            (angle_short, "Benefit", "Unpinned"),
            (f"Meet {prod_short}", "Product", "Unpinned"),
            (f"See {prod_short} Details", "CTA", "Unpinned"),
            (f"Order {brand_short} Online", "CTA", "Unpinned"),
            (f"{brand_short} Online Store", "Brand", "Unpinned"),
        ]
    elif norm_type == "competitor_comparison":
        vs_hl = f"{brand_short} vs {comp_short}" if len(f"{brand_short} vs {comp_short}") <= 30 else f"Compare {comp_short}"
        raw_hl_pool = [
            (vs_hl, "Comparison", "H1"),
            (f"Compare {brand_short} First", "Comparison", "H1"),
            (kw1, "Keyword Match", "Unpinned"),
            (spec_1, "Material/Spec", "H2"),
            (f"Why Switch To {brand_short}", "Comparison", "H2"),
            (f"Compare {prod_short} Specs", "CTA", "H3"),
            (rebuttal_short, "Proof", "Unpinned"),
            (f"No More {pain_short[:18]}", "Objection", "Unpinned"),
            (price_hl, "Offer", "Unpinned"),
            (spec_2, "Material/Spec", "Unpinned"),
            (proof_short, "Proof", "Unpinned"),
            (f"Meet {prod_short}", "Product", "Unpinned"),
            (angle_short, "Benefit", "Unpinned"),
            (f"Upgrade From {comp_short}", "Comparison", "Unpinned"),
            (f"Shop {brand_short} Direct", "CTA", "Unpinned"),
            (spec_3, "Material/Spec", "Unpinned"),
            (phrase_1, "Brand", "Unpinned"),
            (kw2, "Keyword Match", "Unpinned"),
            ("Side By Side Specs", "Comparison", "Unpinned"),
            (f"See {prod_short} Details", "CTA", "Unpinned"),
        ]
    elif norm_type == "pmax_asset_group":
        raw_hl_pool = [
            (pname, "Product", "H1"),
            (kw1, "Keyword Match", "Unpinned"),
            (spec_1, "Material/Spec", "H2"),
            (phrase_1, "Benefit", "H2"),
            (f"Shop {brand_short} Direct", "CTA", "H3"),
            (kw2, "Keyword Match", "Unpinned"),
            (spec_2, "Material/Spec", "Unpinned"),
            (price_hl, "Offer", "Unpinned"),
            (proof_short, "Proof", "Unpinned"),
            (rebuttal_short, "Proof", "Unpinned"),
            (angle_short, "Benefit", "Unpinned"),
            (f"Built For {av.get('name', 'Daily Use').replace('The ', '')}", "Audience", "Unpinned"),
            (spec_3, "Material/Spec", "Unpinned"),
            (phrase_2, "Benefit", "Unpinned"),
            (f"Order {prod_short} Today", "CTA", "Unpinned"),
            (f"{brand_short} Official Site", "Brand", "Unpinned"),
            (f"Zero {pain_short[:22]}", "Objection", "Unpinned"),
            (f"Compare {prod_short} Range", "CTA", "Unpinned"),
            (f"See {prod_short} Details", "CTA", "Unpinned"),
            (f"Upgrade With {brand_short}", "CTA", "Unpinned"),
        ]
    else:  # rsa_search
        raw_hl_pool = [
            (kw1, "Keyword Match", "H1"),
            (pname, "Product", "H1"),
            (spec_1, "Material/Spec", "H2"),
            (angle_short, "Benefit", "H2"),
            (f"Shop {brand_short} Direct", "CTA", "H3"),
            (kw2, "Keyword Match", "Unpinned"),
            (spec_2, "Material/Spec", "Unpinned"),
            (rebuttal_short, "Proof", "Unpinned"),
            (price_hl, "Offer", "Unpinned"),
            (proof_short, "Proof", "Unpinned"),
            (phrase_1, "Brand", "Unpinned"),
            (spec_3, "Material/Spec", "Unpinned"),
            (f"End {pain_short[:24]}", "Objection", "Unpinned"),
            (f"{brand_short} Official Store", "Brand", "Unpinned"),
            (f"Order {prod_short} Online", "CTA", "Unpinned"),
            (phrase_2, "Benefit", "Unpinned"),
            (f"Compare {prod_short} Specs", "Comparison", "Unpinned"),
            (_fit_google_text(pwhat, 30), "Product", "Unpinned"),
            (f"{brand_short} {category[:18].title()}", "Brand", "Unpinned"),
            (f"Get {prod_short} Direct", "CTA", "Unpinned"),
        ]

    # Candidate Long Headlines (5 items <= 90)
    raw_lh_pool = [
        (f"{pname} by {brand_name}: {pbenefit} ({spec_1})", "Benefit + Spec"),
        (f"{eff_angle}. Made with {pfeats_raw or spec_1}.", "Mechanism"),
        (f"Switch to {pname} ({pprice}): {rebuttal}." if pprice else f"Switch to {pname}: {rebuttal}.", "Offer + Proof"),
        (f"{brand_name} vs {comp_primary}: compare {spec_1} and {spec_2} side by side.", "Comparison")
        if norm_type == "competitor_comparison"
        else (f"{brand_name} {prod_short}: {proof_line[:52] or pbenefit}.", "Social Proof" if proof_line else "Benefit"),
        (f"Shop {pname} direct from {brand_name}: {pwhat}.", "Direct CTA"),
    ]

    # Candidate Descriptions (4 for RSA/brand/comp, 5 for pmax_asset_group, <= 90)
    desc_target_count = 5 if norm_type == "pmax_asset_group" else 4
    raw_desc_pool = [
        (f"{pname}: {pbenefit}. Features {pfeats_raw or spec_1}. Shop {brand_name} direct.", "Benefit + Keyword", "D1"),
        (f"Tired of {pain_short.lower()}? {rebuttal}. Built for {av.get('name', 'daily buyers').lower()}.", "Objection + Proof", "D2"),
        (f"{eff_angle}. {usps[0] if usps else pwhat}. Order {prod_short} starting at {pprice}." if pprice else f"{eff_angle}. {usps[0] if usps else pwhat}. Order {prod_short} direct.", "Offer + USP", "Unpinned"),
        (f"Compare {brand_name} vs {comp_primary}: {spec_1}, {spec_2}, {spec_3}.", "Comparison", "Unpinned")
        if norm_type == "competitor_comparison"
        else (f"Official {brand_name} store: {pwhat}. {usps[1] if len(usps) > 1 else spec_2}.", "Brand", "Unpinned"),
        (f"Explore {kw_list[0]} with {brand_name}: {spec_1}.", "Keyword Discovery", "Unpinned"),
    ]

    # The words: AI writes them; the template pools above only fill gaps (each line says which, in "source").
    copy_res: dict = {"ok": False, "error": "AI writing was switched off for this run"}
    if use_ai:
        copy_res = _write_google_copy(
            root,
            ctx=ctx,
            prod=prod,
            av=av,
            campaign_type=norm_type,
            intent_tier=norm_tier,
            keywords=kw_list,
            angle=eff_angle,
            comp_primary=comp_primary,
            past_headlines=past_hl_list,
            past_insights=past_insights,
            desc_count=desc_target_count,
            use_ai=use_ai,
            ai_caller=ai_caller,
            checker=checker,
        )
    ai_data = (copy_res.get("data") or {}) if copy_res.get("ok") else {}
    ai_hl_pool = [(*_google_ai_line(x, ("H1", "H2", "H3")), "ai") for x in (ai_data.get("headlines") or [])]
    ai_lh_pool = [(*_google_ai_line(x, ())[:2], "ai") for x in (ai_data.get("long_headlines") or [])]
    ai_desc_pool = [(*_google_ai_line(x, ("D1", "D2")), "ai") for x in (ai_data.get("descriptions") or [])]
    raw_hl_pool = [*[r for r in ai_hl_pool if r[0]], *[(t, a, p, "template") for t, a, p in raw_hl_pool]]
    raw_lh_pool = [*[r for r in ai_lh_pool if r[0]], *[(t, a, "template") for t, a in raw_lh_pool]]
    raw_desc_pool = [*[r for r in ai_desc_pool if r[0]], *[(t, a, p, "template") for t, a, p in raw_desc_pool]]
    cut_counts = {"headline": 0, "long headline": 0, "description": 0, "sitelink": 0, "callout": 0}
    google_limits = {"headline": "30", "long headline": "90", "description": "90", "sitelink": "25 and 35",
                     "callout": "25"}

    # Strict programmatic assembly & validation for Headlines (15 <= 30)
    headlines: list[dict] = []
    hl_texts: list[str] = []
    for raw_t, ang, pin, src in raw_hl_pool:
        sanitized = _sanitize_banned_claims(raw_t, banned_claims)
        fitted = _fit_google_text(sanitized, 30)
        if not fitted or len(fitted) < 4:
            continue
        if _GOOGLE_GENERIC_WEAK_RE.match(fitted):
            continue
        if _google_jaccard_too_close(fitted, hl_texts, threshold=0.72):
            continue
        if src == "ai" and len(sanitized) > 30:
            cut_counts["headline"] += 1
        hl_texts.append(fitted)
        headlines.append({
            "text": fitted,
            "chars": len(fitted),
            "limit": 30,
            "angle": _clean_text(ang),
            "pin": pin,
            "source": src,
        })
        if len(headlines) == 15:
            break

    # Deterministic fallback fill if sparse Brand Brain produced < 15 distinct candidates
    fallback_slots = [
        (f"{brand_short} {prod_short}", "Brand", "Unpinned"),
        (f"See {prod_short}", "Product", "Unpinned"),
        (f"{prod_short} Daily Use", "Benefit", "Unpinned"),
        (f"{brand_short} Store", "Brand", "Unpinned"),
        (f"Browse {category[:18].title()}", "CTA", "Unpinned"),
        (f"Order {brand_short} Direct", "CTA", "Unpinned"),
        (f"{prod_short} Details", "Product", "Unpinned"),
        (f"Shop {category[:20].title()}", "Keyword Match", "Unpinned"),
    ]
    for idx_fb in range(25):
        if len(headlines) >= 15:
            break
        base_fb, ang_fb, pin_fb = fallback_slots[idx_fb % len(fallback_slots)]
        cand_raw = base_fb if idx_fb < len(fallback_slots) else f"{prod_short[:18]} V{idx_fb + 1}"
        fitted = _fit_google_text(_sanitize_banned_claims(cand_raw, banned_claims), 30, fallback=f"{brand_short} Item {idx_fb + 1}")
        if fitted and not _google_jaccard_too_close(fitted, hl_texts, threshold=0.88):
            hl_texts.append(fitted)
            headlines.append({"text": fitted, "chars": len(fitted), "limit": 30, "angle": ang_fb, "pin": pin_fb})
    while len(headlines) < 15:
        n_idx = len(headlines) + 1
        fitted = _fit_google_text(f"{brand_short} {prod_short[:10]} #{n_idx}", 30, fallback=f"Option {n_idx}")
        hl_texts.append(fitted)
        headlines.append({"text": fitted, "chars": len(fitted), "limit": 30, "angle": "Variant", "pin": "Unpinned"})

    # Long Headlines (5 <= 90)
    long_headlines: list[dict] = []
    lh_texts: list[str] = []
    for raw_t, ang, src in raw_lh_pool:
        sanitized = _sanitize_banned_claims(raw_t, banned_claims)
        fitted = _fit_google_text(sanitized, 90)
        if fitted and fitted.lower() not in [x.lower() for x in lh_texts]:
            if src == "ai" and len(sanitized) > 90:
                cut_counts["long headline"] += 1
            lh_texts.append(fitted)
            long_headlines.append({"text": fitted, "chars": len(fitted), "limit": 90, "angle": _clean_text(ang), "source": src})
        if len(long_headlines) == 5:
            break
    while len(long_headlines) < 5:
        n_idx = len(long_headlines) + 1
        fitted = _fit_google_text(f"{brand_name} {pname}: {pbenefit} (#{n_idx})", 90, fallback=pname)
        lh_texts.append(fitted)
        long_headlines.append({"text": fitted, "chars": len(fitted), "limit": 90, "angle": "Benefit"})

    # Descriptions (4 or 5 <= 90)
    descriptions: list[dict] = []
    desc_texts: list[str] = []
    for raw_t, ang, pin, src in raw_desc_pool:
        sanitized = _sanitize_banned_claims(raw_t, banned_claims)
        fitted = _fit_google_text(sanitized, 90)
        if fitted and fitted.lower() not in [x.lower() for x in desc_texts]:
            if src == "ai" and len(sanitized) > 90:
                cut_counts["description"] += 1
            desc_texts.append(fitted)
            descriptions.append({"text": fitted, "chars": len(fitted), "limit": 90, "angle": _clean_text(ang), "pin": pin, "source": src})
        if len(descriptions) == desc_target_count:
            break
    while len(descriptions) < desc_target_count:
        n_idx = len(descriptions) + 1
        fitted = _fit_google_text(f"Shop {pname} direct from {brand_name}. {rebuttal} (#{n_idx}).", 90, fallback=pname)
        desc_texts.append(fitted)
        descriptions.append({"text": fitted, "chars": len(fitted), "limit": 90, "angle": "CTA", "pin": "Unpinned"})

    # Display Paths (<= 15)
    path1_raw = prod_short.split()[-1] if prod_short.split() else category.split()[0]
    if norm_type == "brand_defense":
        path2_raw = "official"
    elif norm_type == "competitor_comparison":
        path2_raw = "compare"
    elif norm_type == "pmax_asset_group":
        path2_raw = "collection"
    else:
        path2_raw = (spec_1.split()[0] if spec_1.split() else "direct")
    display_paths = {
        "path1": _fit_display_path(path1_raw, 15, fallback="products"),
        "path2": _fit_display_path(path2_raw, 15, fallback="shop"),
    }

    # Sitelinks (4 items: title<=25, desc1<=35, desc2<=35)
    catalog = (ctx.get("products") or {}).get("catalog") or []
    other_prod = next((c for c in catalog if c.get("name") and c["name"].lower() != pname.lower()), None)
    prod_url_path = urllib.parse.urlsplit(str(prod.get("url") or "")).path or f"/products/{_fit_display_path(pname, 30)}"
    other_url_path = (
        urllib.parse.urlsplit(str(other_prod.get("url") or "")).path or f"/products/{_fit_display_path(other_prod['name'], 30)}"
        if other_prod else "/collections/all"
    )
    raw_sitelinks = [
        (
            f"Shop {prod_short}",
            f"{spec_1}" if spec_1 else pbenefit,
            f"Direct price {pprice}" if pprice else f"Official {brand_short} catalog",
            prod_url_path,
        ),
        (
            f"{other_prod['name']}" if other_prod else "Full Range",
            _clean_text(other_prod.get("core_benefit") or pbenefit) if other_prod else f"Explore {brand_short} lineup",
            _clean_text(other_prod.get("key_features") or spec_2) if other_prod else f"Every {brand_short} product",
            other_url_path,
        ),
        (
            "Buyer Reviews" if quotes else f"About {prod_short}",
            proof_short,
            "In their own words" if quotes else spec_2,
            "/pages/reviews" if quotes else prod_url_path,
        ),
        (
            "Compare & Specs" if norm_type == "competitor_comparison" else "Questions Answered",
            f"{brand_short} vs {comp_short}" if norm_type == "competitor_comparison" else rebuttal_short,
            "Side by side specs" if norm_type == "competitor_comparison" else f"Direct {brand_short} support",
            "/pages/compare" if norm_type == "competitor_comparison" else "/pages/faq",
        ),
    ]
    page_paths = {
        "product": prod_url_path,
        "other_product": other_url_path,
        "reviews": "/pages/reviews",
        "compare": "/pages/compare",
        "collection": "/collections/all",
        "returns": "/pages/returns",
        "contact": "/pages/contact",
    }
    ai_sitelinks = []
    for row in _ai_rows(ai_data, "sitelinks"):
        sl_t, sl_d1, sl_d2 = (_clean_text(row.get(k)) for k in ("title", "desc1", "desc2"))
        if sl_t and sl_d1 and sl_d2:
            if len(sl_t) > 25 or len(sl_d1) > 35 or len(sl_d2) > 35:
                cut_counts["sitelink"] += 1
            page = str(row.get("page") or "").strip().lower()
            ai_sitelinks.append((sl_t, sl_d1, sl_d2, page_paths.get(page, "/collections/all"), "ai"))
    raw_sitelinks = [*ai_sitelinks, *[(*sl, "template") for sl in raw_sitelinks]][:4]
    sitelinks: list[dict] = []
    for sl_t, sl_d1, sl_d2, sl_url, src in raw_sitelinks:
        sitelinks.append({
            "title": _fit_google_text(_sanitize_banned_claims(sl_t, banned_claims), 25, fallback="Explore Catalog"),
            "desc1": _fit_google_text(_sanitize_banned_claims(sl_d1, banned_claims), 35, fallback=_fit_google_text(pwhat, 35, fallback=prod_short)),
            "desc2": _fit_google_text(_sanitize_banned_claims(sl_d2, banned_claims), 35, fallback="Order direct online"),
            "url_hint": _clean_text(sl_url or "/collections/all"),
            "source": src,
        })

    # Callouts (4 strings <= 25)
    ai_callouts = [_clean_text(x) for x in (ai_data.get("callouts") or []) if isinstance(x, str) and _clean_text(x)]
    raw_callouts = [
        *ai_callouts,
        spec_1,
        rebuttal_short,
        spec_2,
        f"Starts At {pprice}" if pprice else f"Direct From {brand_short}",
        proof_short,
    ]
    callouts: list[str] = []
    callouts_from_ai = 0
    for i_c, raw_c in enumerate(raw_callouts):
        sanitized = _sanitize_banned_claims(raw_c, banned_claims)
        fc = _fit_google_text(sanitized, 25)
        if fc and fc.lower() not in [x.lower() for x in callouts]:
            if i_c < len(ai_callouts):
                callouts_from_ai += 1
                if len(sanitized) > 25:
                    cut_counts["callout"] += 1
            callouts.append(fc)
        if len(callouts) == 4:
            break
    while len(callouts) < 4:
        callouts.append(_fit_google_text(f"{brand_short} Direct #{len(callouts) + 1}", 25))

    # Who wrote it, and every place a platform limit changed an AI line
    n_ai_lines = (sum(1 for x in [*headlines, *long_headlines, *descriptions, *sitelinks] if x.get("source") == "ai")
                  + callouts_from_ai)
    limit_notes = [
        f"{n} AI {kind}(s) went over Google's {google_limits[kind]} character limit and were cut at a word break."
        for kind, n in cut_counts.items() if n
    ]
    if n_ai_lines:
        n_tmpl_hl = sum(1 for h_ in headlines if h_.get("source") != "ai")
        n_tmpl_desc = sum(1 for d_ in descriptions if d_.get("source") != "ai")
        if n_tmpl_hl or n_tmpl_desc:
            limit_notes.append(
                f"{n_tmpl_hl} of 15 headlines and {n_tmpl_desc} of {desc_target_count} descriptions came from the "
                "fact-only template, because AI lines were taken out by the Brand Brain check, too alike, or missing.")
    copy_label = _copy_label(copy_res, limit_notes, used_ai=n_ai_lines > 0)
    ai_enriched = copy_label["copy_source"] == "ai"

    business_name = _fit_google_text(brand_name, 25, fallback="Official Store")
    shopping_titles = _build_shopping_titles(root, prod, brand_name, category)

    # Keyword coverage %
    combined_copy = " ".join([h["text"] for h in headlines] + [d["text"] for d in descriptions] + [l["text"] for l in long_headlines]).lower()
    matched_kws = 0
    for kw in kw_list:
        ktoks = [t for t in re.findall(r"[a-z0-9]{3,}", kw.lower()) if t not in _GOOGLE_STOPWORDS]
        if not ktoks:
            continue
        if kw.lower() in combined_copy or all(t in combined_copy for t in ktoks):
            matched_kws += 1
    kw_cov_pct = round((matched_kws / len(kw_list)) * 100.0, 1) if kw_list else 100.0

    cta_map = {
        "rsa_search": "Shop Now",
        "pmax_asset_group": "Shop Now",
        "brand_defense": "Visit Official Site",
        "competitor_comparison": "Compare Specs",
    }

    upgrade_rationale = list(past_insights.get("upgrade_rationale") or [])
    if not upgrade_rationale:
        upgrade_rationale = [
            (f"AI wrote 15 distinct headlines of 30 characters or less for {pname}, checked against the {brand_name} "
             "Brand Brain facts." if ai_enriched else
             f"Built 15 distinct <=30-char RSA headlines from the {brand_name} Brand Brain facts and {pname} specs."),
            "Front-loaded 3 Shopping Feed titles inside the 70-char matching zone (Product Type -> Material -> Colour -> Size -> Feature -> Brand).",
        ]

    pack_id = _new_id("gcp")
    pack = _clean_obj({
        "id": pack_id,
        "created_at": _now_iso(),
        "brand_name": brand_name,
        "business_name": business_name,
        "domain": domain,
        "product": pname,
        "product_url": _clean_text(prod.get("url") or ctx.get("store_url") or ""),
        "campaign_type": norm_type,
        "intent_tier": norm_tier,
        "angle": eff_angle,
        "keywords": kw_list,
        "headlines": headlines,
        "long_headlines": long_headlines,
        "descriptions": descriptions,
        "display_paths": display_paths,
        "sitelinks": sitelinks,
        "callouts": callouts,
        "shopping_titles": shopping_titles,
        "cta_label": cta_map.get(norm_type, "Shop Now"),
        "keyword_coverage_pct": kw_cov_pct,
        "past_headline_insights": past_insights,
        "upgrade_rationale": upgrade_rationale,
        "ai_enriched": ai_enriched,
        **copy_label,
        "brain_hash": ctx.get("brain_hash") or "",
    })
    pack["validation"] = _validate_google_copy_pack(pack, desc_target_count)

    stored = _load_google_copy_state_raw(root)
    stored["packs"] = [pack, *(stored.get("packs") or [])][:30]
    stored["latest_pack"] = pack
    _save_google_copy_state_raw(root, stored)

    try:
        from core.engine import coherence

        ev_fn = getattr(coherence, "append_loop_event", None) or getattr(coherence, "record_cross_desk_event", None)
        if ev_fn is not None:
            ev_fn(
                root,
                "creative_google_pack_generated",
                source_desk="creative_desk",
                target_desk="google_ads",
                summary=f"Generated Google Copy Pack ({norm_type}) for {pname} ({len(headlines)} headlines, {len(descriptions)} descriptions)",
                details={
                    "pack_id": pack_id,
                    "campaign_type": norm_type,
                    "intent_tier": norm_tier,
                    "product": pname,
                    "keyword_coverage_pct": kw_cov_pct,
                },
            )
    except Exception:
        pass

    return {
        "ok": True,
        "pack": pack,
        **pack,
    }


def export_google_ads_editor_csv(root: Path, pack_id: str | None = None) -> tuple[bytes, str, str]:
    """Export the active or specified Google Copy Pack as a Google Ads Editor compatible UTF-8 CSV."""
    root = Path(root)
    stored = _load_google_copy_state_raw(root)
    packs = stored.get("packs") or []
    pack = None
    if pack_id:
        pack = next((p for p in packs if p.get("id") == pack_id), None)
        if pack is None:
            raise ValueError(f"Google Copy Pack '{pack_id}' not found")
    else:
        pack = stored.get("latest_pack") or (packs[0] if packs else None)
    if not pack:
        raise ValueError("No Google Copy Pack generated yet. Generate a pack before exporting CSV.")

    headers = [
        "Row Type",
        "Campaign Type",
        "Ad Group / Asset Group",
        *[f"Headline {i}" for i in range(1, 16)],
        *[f"Description {i}" for i in range(1, 5)],
        "Path 1",
        "Path 2",
        "Sitelink Titles",
        "Callouts",
        "Shopping Title",
    ]
    hl_texts = [_clean_text(h.get("text") or "") for h in (pack.get("headlines") or [])[:15]]
    while len(hl_texts) < 15:
        hl_texts.append("")
    desc_texts = [_clean_text(d.get("text") or "") for d in (pack.get("descriptions") or [])[:4]]
    while len(desc_texts) < 4:
        desc_texts.append("")
    dp = pack.get("display_paths") or {}
    sitelinks = pack.get("sitelinks") or []
    callouts = [_clean_text(c) for c in (pack.get("callouts") or [])]
    shopping_titles = [_clean_text(t) for t in (pack.get("shopping_titles") or [])]

    ctype = _clean_text(pack.get("campaign_type") or "rsa_search")
    ag_name = _clean_text(f"{pack.get('product') or 'Catalog'} - {pack.get('intent_tier') or 'tier1'}")
    row_type = "PMax Asset Group" if ctype == "pmax_asset_group" else "Responsive Search Ad"

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=headers, extrasaction="ignore", lineterminator="\n")
    w.writeheader()

    main_row: dict[str, str] = {
        "Row Type": row_type,
        "Campaign Type": ctype,
        "Ad Group / Asset Group": ag_name,
        "Path 1": _clean_text(dp.get("path1") or ""),
        "Path 2": _clean_text(dp.get("path2") or ""),
        "Sitelink Titles": " | ".join(_clean_text(sl.get("title") or "") for sl in sitelinks),
        "Callouts": " | ".join(callouts),
        "Shopping Title": shopping_titles[0] if shopping_titles else "",
    }
    for i, txt in enumerate(hl_texts, start=1):
        main_row[f"Headline {i}"] = txt
    for i, txt in enumerate(desc_texts, start=1):
        main_row[f"Description {i}"] = txt
    w.writerow(main_row)

    lh_texts = [_clean_text(lh.get("text") or "") for lh in (pack.get("long_headlines") or [])[:5]]
    desc_5 = _clean_text((pack.get("descriptions") or [])[4].get("text") or "") if len(pack.get("descriptions") or []) > 4 else ""
    if lh_texts or desc_5:
        pmax_row: dict[str, str] = {
            "Row Type": "PMax Long Headlines",
            "Campaign Type": ctype,
            "Ad Group / Asset Group": ag_name,
            "Description 1": desc_5,
            "Shopping Title": shopping_titles[1] if len(shopping_titles) > 1 else "",
        }
        for i, txt in enumerate(lh_texts, start=1):
            pmax_row[f"Headline {i}"] = txt
        w.writerow(pmax_row)

    for sl in sitelinks:
        w.writerow({
            "Row Type": "Sitelink",
            "Campaign Type": ctype,
            "Ad Group / Asset Group": _clean_text(sl.get("title") or ""),
            "Description 1": _clean_text(sl.get("desc1") or ""),
            "Description 2": _clean_text(sl.get("desc2") or ""),
            "Path 1": _clean_text(sl.get("url_hint") or ""),
            "Sitelink Titles": _clean_text(sl.get("title") or ""),
        })

    for st in shopping_titles[1:]:
        w.writerow({
            "Row Type": "Shopping Feed Title",
            "Campaign Type": ctype,
            "Ad Group / Asset Group": ag_name,
            "Shopping Title": st,
        })

    csv_bytes = _clean_text(buf.getvalue()).encode("utf-8")
    return csv_bytes, "text/csv; charset=utf-8", "google_ads_copy.csv"
