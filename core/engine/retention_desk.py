"""Retention Desk engine: email, SMS, WhatsApp and push (PRD-08 sections 2 and 4.2).

Everything is stored per brand under `<root>/outputs/retention_desk/` with atomic JSON writes:
    emails/<id>.json (+ <id>.html)   email objects with modules, HTML, text version, checks, sources, cards
    flows/<id>.json                  flow objects; every step points at its saved message (message_ref)
    messages/<id>.json               SMS, WhatsApp template and push objects
    audit.json                       last audit (score, every check, ranked fixes)
    calendar.json                    last campaign calendar
    platform/<platform>_snapshot.json written by core/connect/messaging_platforms.py (read-only pulls)
    push_log.jsonl                   one line per push attempt (payload hash, remote ids, who, when)
    settings.json                    retention settings (platform_writes, platform ids)

Public functions (the console routes call exactly these):
    get_state, get_brand_kit, generate_email, revise_email, render_email_preview, export_email, lint_email,
    plan_flows, generate_flow, generate_message, lint_sms, lint_whatsapp, lint_push, build_calendar, run_audit,
    pull_platform, import_platform_csv, preview_push, push_to_platform, get_push_log
    extras the routes look for: get_item, revise_message, export_message

Hard rules:
  - Drafts only. This module never sends or schedules anything. Pushes go through messaging_platforms, need
    confirm=True, respect `retention.platform_writes`, and every attempt is logged.
  - Keys stay hidden. Nothing here reads, returns or logs a key value; errors are scrubbed.
  - No invented offers, prices or reviews. Offers, prices and proof come from the Brand Brain, store data or the
    owner's own input, and every field of the brand kit says where it came from. Missing stays empty.
  - No em dashes anywhere in generated output; all copy runs through brand_grounding.clean_slop_copy and
    lint_copy_quality.
  - Brand wall: no brand names, domains or SKUs in this file.
  - Every network call is injectable (`dns_resolver=`, `transport=`); tests never touch the network.
"""

from __future__ import annotations

import csv
import html as _html
import inspect
import json
import math
import re
import secrets
import statistics
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from core import env_util
from core.engine import brand_brain, brand_grounding

EM_DASH = "\u2014"
REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_DIR = REPO_ROOT / "knowledge" / "retention"   # tests may point this at a tmp folder
KNOWLEDGE_FILES = ("flow_blueprints", "copy_frameworks", "segments", "audit_checklist", "email_recipes",
                   "compliance", "benchmarks")

DESK_DIR = Path("outputs") / "retention_desk"
FLOW_KEYS = ("welcome", "abandoned_checkout", "abandoned_cart", "browse_abandon", "post_purchase_education",
             "review_request", "replenishment", "winback", "vip", "sunset")
STAGES = ("starting", "growing", "established")
MODULE_TYPES = ("header", "hero", "text", "product_feature", "product_grid", "proof", "offer", "steps", "faq",
                "founder_note", "cta", "divider", "footer")
CHANNELS = ("email", "sms", "whatsapp", "push")
MESSAGE_CHANNELS = ("sms", "whatsapp", "push")
JURISDICTIONS = ("global", "US", "IN", "UK", "EU")
PLATFORMS = ("klaviyo", "whatsapp", "onesignal")
SECRET_KEYS = ("KLAVIYO_PRIVATE_API_KEY", "WHATSAPP_TOKEN", "WHATSAPP_BUSINESS_ACCOUNT_ID", "ONESIGNAL_APP_ID",
               "ONESIGNAL_API_KEY")

# ------------------------------------------------------------------ stage thresholds
# A brand's stage comes from its own numbers: the average of its last three complete months of store orders and
# revenue (warehouse store_monthly_report, else orders_enriched, else safe.orders_daily). The stage is the higher of
# the two readings when both exist, because a high-price brand can have few orders and a real email program.
#   orders a month:   starting under 300, growing 300 to 2,999, established 3,000 and up
#   revenue a month:  per currency below (about USD 30k and USD 300k a month as the two lines)
# With no order data at all the plan starts at "starting" and says so.
STAGE_ORDER_LINES = (300, 3000)
STAGE_REVENUE_LINES = {
    "INR": (2_500_000, 25_000_000),
    "USD": (30_000, 300_000),
    "CAD": (40_000, 400_000),
    "AUD": (45_000, 450_000),
    "GBP": (25_000, 250_000),
    "EUR": (28_000, 280_000),
}
STAGE_MONTHS = 3
MIN_REPEAT_GAPS = 8           # fewer repeat gaps than this and the blueprint default is used for replenishment
MIN_PRODUCT_GAPS = 5          # per product line in the replenishment detail
MIN_GAP_DAYS = 4              # a second order within 3 days is a split or fixed order, not a refill

# Default campaign caps when segments.json gives none (sends, per days). Read from the segment's own `use_for` text
# first (exclude, occasional, lower cap), then these. Each brand can override with segments.json `frequency_cap`.
DEFAULT_ENGAGED_CAP = {"starting": 2, "growing": 3, "established": 4}
DEFAULT_SENDS_PER_WEEK = {"starting": 1, "growing": 2, "established": 3}

EMAIL_MAX_BYTES = 102 * 1024   # Gmail clips messages above about 102 KB
SUBJECT_WARN, SUBJECT_MAX = 50, 90
PREVIEW_MIN, PREVIEW_MAX = 40, 110

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$")
_NOTE_RE = re.compile(
    r"\s*\[(?:owner|source|verify|cited|observed|inferred|missing|conflict|assumption|guess|estimate|unknown)\b[^\]]*\]",
    re.I)
_PLACEHOLDER_RE = re.compile(
    r"(?i)\b(?:use case|solves primary|tbd|not captured|not known|unknown|n/a|to confirm|confirm terms|placeholder|"
    r"lorem|look up sku|missing)\b")
_STOP = {"the", "a", "an", "and", "or", "of", "for", "with", "in", "on", "to", "by", "set", "pack", "your", "our",
         "is", "at", "from", "inch", "inches"}


class RetentionKnowledgeMissing(FileNotFoundError):
    """A knowledge/retention/*.json file the engine needs is not there yet."""


# ------------------------------------------------------------------ small helpers

def _clean(val) -> str:
    """One line of clean text: no em dashes, no [owner: ...] source notes, no markdown bold, single spaces."""
    s = brand_brain.strip_em_dashes(str(val or ""))
    s = _NOTE_RE.sub("", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s).replace("**", "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _clean_obj(obj):
    if isinstance(obj, str):
        return brand_brain.strip_em_dashes(obj)
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _desk(root: Path) -> Path:
    return Path(root) / DESK_DIR


def _read_json(path: Path, default):
    try:
        if Path(path).is_file():
            return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return default


def _write_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(_clean_obj(data), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(brand_brain.strip_em_dashes(text), encoding="utf-8")
    tmp.replace(path)


def _read_text(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace") if Path(path).is_file() else ""
    except OSError:
        return ""


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(3)}"


def _safe_id(item_id: str) -> str:
    s = str(item_id or "").strip()
    if not s or ".." in s or not _ID_RE.match(s):
        raise ValueError("That id is not valid.")
    return s


def _slug(text: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:64]
    return s or fallback


def _toks(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", str(text or "").lower()) if t not in _STOP and len(t) > 1}


def _match_score(a: str, b: str) -> float:
    ta, tb = _toks(a), _toks(b)
    if not ta or not tb:
        return 0.0
    shared = len(ta & tb)
    if shared < 2 and not (len(ta) == 1 or len(tb) == 1):
        return 0.0
    return shared / min(len(ta), len(tb))


def _first_sentence(text: str, max_words: int = 32) -> str:
    s = _clean(text)
    if not s:
        return ""
    m = re.match(r"(.+?[.!?])(?:\s|$)", s)
    out = m.group(1) if m else s
    words = out.split()
    if len(words) > max_words:
        out = " ".join(words[:max_words]).rstrip(",;:") + "."
    if out and out[-1] not in ".!?":
        out += "."
    return out


def _sentence(text: str) -> str:
    s = _clean(text).strip().strip('"').strip()
    if not s:
        return ""
    s = s[0].upper() + s[1:]
    if s[-1] not in ".!?":
        s += "."
    return s


def _lower_first(text: str) -> str:
    s = str(text or "")
    if len(s) > 1 and s[0].isupper() and not s[1].isupper():
        return s[0].lower() + s[1:]
    return s


def _is_placeholder(text: str) -> bool:
    s = _clean(text)
    return (not s) or bool(_PLACEHOLDER_RE.search(s)) or brand_brain._is_placeholder(s)


def _strip_label(text: str) -> tuple[str, str]:
    """'Standing offer: Rs 299 off' -> ('Standing offer', 'Rs 299 off')."""
    s = _clean(text)
    m = re.match(r"^([A-Z][A-Za-z0-9 /&'-]{1,40}):\s+(.+)$", s)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", s


def _quoted_or_plain(text: str) -> str:
    """Key phrase lines like 'Master line: "Short line here."' -> 'Short line here.'."""
    s = _clean(text)
    m = re.search(r"[\"\u201c]([^\"\u201d]{3,120})[\"\u201d]", s)
    if m:
        return m.group(1).strip()
    return _strip_label(s)[1].strip('" ')


def _host(url: str) -> str:
    try:
        h = urllib.parse.urlsplit(url if "//" in str(url) else f"https://{url}").hostname or ""
    except ValueError:
        return ""
    return h.lower()


def _strip_query(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    if not p.scheme or not p.netloc:
        return ""
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def _is_product_url(url: str) -> bool:
    try:
        path = urllib.parse.urlsplit(url).path or ""
    except ValueError:
        return False
    return len(path.strip("/")) > 0


_PRICE_RE = re.compile(r"(?:\u20b9|Rs\.?|INR|\$|USD|\u20ac|EUR|\u00a3|GBP)\s?\d[\d,]*(?:\.\d+)?", re.I)


def _price_text(raw: str) -> str:
    m = _PRICE_RE.search(_clean(raw))
    return m.group(0).strip() if m else ""


def _price_num(raw: str) -> float | None:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(raw or ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _money(amount: float | None, currency: str) -> str:
    if amount is None:
        return ""
    sym = {"INR": "\u20b9", "USD": "$", "EUR": "\u20ac", "GBP": "\u00a3", "CAD": "CA$", "AUD": "A$"}.get(
        str(currency or "").upper(), "")
    num = f"{amount:,.0f}" if float(amount).is_integer() else f"{amount:,.2f}"
    if str(currency or "").upper() == "INR":
        whole = int(round(amount))
        s = str(whole)
        if len(s) > 3:
            head, tail = s[:-3], s[-3:]
            head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
            num = f"{head},{tail}"
    return f"{sym}{num}" if sym else f"{num} {currency}".strip()


def _scrub(text: str, root: Path | None = None) -> str:
    """Remove any key value or auth header from text before it is returned or logged."""
    s = str(text or "")
    if root is not None:
        try:
            env = env_util.load_env(Path(root))
        except Exception:
            env = {}
        for k in SECRET_KEYS:
            v = (env.get(k) or "").strip()
            if len(v) >= 4:
                s = s.replace(v, "[hidden]")
    s = re.sub(r"(?i)(klaviyo-api-key|bearer|authorization:?|basic)\s+[A-Za-z0-9._\-=+/]{6,}", r"\1 [hidden]", s)
    s = re.sub(r"\b(pk_[A-Za-z0-9_]{10,}|EAA[A-Za-z0-9]{16,}|os_v2_[A-Za-z0-9_]{8,})", "[hidden]", s)
    s = re.sub(r"(?i)\b(access_token|api_key|token)=[^&\s\"']+", r"\1=[hidden]", s)
    return s


# ------------------------------------------------------------------ knowledge (lazy, read by schema)

def _knowledge(name: str) -> dict:
    path = Path(KNOWLEDGE_DIR) / f"{name}.json"
    if not path.is_file():
        raise RetentionKnowledgeMissing(
            f"The retention knowledge file knowledge/retention/{name}.json is missing, so this step cannot run yet. "
            "It is built with the retention playbook cards (PRD-08 section 4.1).")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RetentionKnowledgeMissing(f"knowledge/retention/{name}.json could not be read: {e}") from None
    if not isinstance(data, dict):
        raise RetentionKnowledgeMissing(f"knowledge/retention/{name}.json is not a JSON object.")
    return data


def _knowledge_optional(name: str) -> dict:
    try:
        return _knowledge(name)
    except RetentionKnowledgeMissing:
        return {}


def _knowledge_status() -> dict:
    return {n: (Path(KNOWLEDGE_DIR) / f"{n}.json").is_file() for n in KNOWLEDGE_FILES}


def _blueprints() -> dict:
    bp = _knowledge("flow_blueprints")
    flows = {f["key"]: f for f in bp.get("flows") or [] if isinstance(f, dict) and f.get("key")}
    return {"raw": bp, "flows": flows}


def _stage_flow_keys(bp: dict, stage: str) -> list[str]:
    stages = (bp.get("raw") or {}).get("stages") or {}
    flows = bp.get("flows") or {}
    by_order = sorted(flows, key=lambda k: (flows[k].get("build_order") or 99, k))

    def expand(st: str, seen: set) -> list[str]:
        out: list[str] = []
        for item in stages.get(st) or []:
            item = str(item)
            if item == "...all":
                out.extend(by_order)
            elif item.startswith("..."):
                ref = item[3:]
                if ref not in seen:
                    out.extend(expand(ref, seen | {ref}))
            else:
                out.append(item)
        return out

    keys = []
    for k in expand(stage, {stage}):
        if k in flows and k not in keys:
            keys.append(k)
    if not keys:   # no stage list: fall back to min_stage on each flow
        rank = {s: i for i, s in enumerate(STAGES)}
        keys = [k for k in by_order if rank.get(flows[k].get("min_stage") or "starting", 0) <= rank.get(stage, 0)]
    return sorted(keys, key=lambda k: (flows[k].get("build_order") or 99, k))


def _frameworks() -> dict:
    fw = _knowledge("copy_frameworks")
    return {f["key"]: f for f in fw.get("frameworks") or [] if isinstance(f, dict) and f.get("key")}


def _recipes() -> dict:
    r = _knowledge("email_recipes")
    return {
        "recipes": {x["key"]: x for x in r.get("recipes") or [] if isinstance(x, dict) and x.get("key")},
        "art": {x["key"]: x for x in r.get("art_directions") or [] if isinstance(x, dict) and x.get("key")},
        "modules": {x["type"]: x for x in r.get("modules") or [] if isinstance(x, dict) and x.get("type")},
    }


def _options() -> dict:
    """Picker lists for the Email studio: [{key, name}] per frameworks, recipes, art directions, flows."""
    out: dict = {"frameworks": [], "subject_frameworks": [], "recipes": [], "art_directions": [], "flows": [],
                 "module_types": list(MODULE_TYPES), "jurisdictions": list(JURISDICTIONS)}

    def nm(x: dict) -> str:
        return _clean(x.get("name") or x.get("key", "").replace("_", " ").capitalize())

    try:
        for fw in _frameworks().values():
            row = {"key": fw["key"], "name": nm(fw), "kind": fw.get("kind"), "best_for": fw.get("best_for") or []}
            if fw.get("kind") == "full_email":
                out["frameworks"].append(row)
            elif fw.get("kind") == "subject":
                out["subject_frameworks"].append(row)
    except RetentionKnowledgeMissing:
        pass
    try:
        r = _recipes()
        out["recipes"] = [{"key": x["key"], "name": nm(x), "tier": x.get("tier"), "best_for": x.get("best_for") or []}
                          for x in r["recipes"].values()]
        out["art_directions"] = [{"key": x["key"], "name": nm(x)} for x in r["art"].values()]
    except RetentionKnowledgeMissing:
        pass
    try:
        bp = _blueprints()["flows"]
        out["flows"] = [{"key": k, "name": _clean(v.get("name") or k)} for k, v in
                        sorted(bp.items(), key=lambda kv: (kv[1].get("build_order") or 99, kv[0]))]
    except RetentionKnowledgeMissing:
        out["flows"] = [{"key": k, "name": k.replace("_", " ").capitalize()} for k in FLOW_KEYS]
    return out


def _cards(root: Path, query: str, limit: int = 4, prefix: str | None = None) -> list[str]:
    """Card ids from the retention desk when it exists; an empty list when it does not yet."""
    try:
        from core.knowledge import desk_rag
        res = desk_rag.retrieve_for_desk(root, "retention", query, limit=max(limit * 2, limit))
    except Exception:
        return []
    ids = [str(c.get("id")) for c in res.get("cards") or [] if c.get("id")]
    if prefix:
        ids = [i for i in ids if i.startswith(prefix)]
    return ids[:limit]


def _card_count() -> int:
    try:
        from core.knowledge.card_retriever import DOMAIN_DIRS, load_cards
        if "email_sms" not in DOMAIN_DIRS:
            return 0
        return len(load_cards(domains="email_sms"))
    except Exception:
        return 0


# ------------------------------------------------------------------ colors

def _hex(raw) -> str:
    s = str(raw or "").strip()
    m = re.fullmatch(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", s)
    if not m:
        return ""
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h.upper()


def _rgb(hx: str) -> tuple[int, int, int]:
    h = _hex(hx) or "#000000"
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _lum(hx: str) -> float:
    def ch(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(hx)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _mix(a: str, b: str, t: float) -> str:
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    r = round(ra + (rb - ra) * t)
    g = round(ga + (gb - ga) * t)
    bl = round(ba + (bb - ba) * t)
    return f"#{r:02X}{g:02X}{bl:02X}"


def _best_text(bg: str, options: list[str]) -> str:
    opts = [o for o in options if _hex(o)]
    return max(opts, key=lambda o: _contrast(bg, o)) if opts else "#FFFFFF"


def _saturation(hx: str) -> float:
    r, g, b = (c / 255.0 for c in _rgb(hx))
    mx, mn = max(r, g, b), min(r, g, b)
    return 0.0 if mx == 0 else (mx - mn) / mx


# ------------------------------------------------------------------ brand kit

def _latest_snapshot(root: Path) -> tuple[dict | None, Path | None]:
    sdir = Path(root) / "outputs" / "landing_desk" / "site_snapshots"
    if not sdir.is_dir():
        return None, None
    best, best_dir = None, None
    for child in sdir.iterdir():
        mf = child / "manifest.json"
        if not child.is_dir() or not mf.is_file():
            continue
        data = _read_json(mf, None)
        if isinstance(data, dict) and (best is None or str(data.get("crawled_at") or "") > str(best.get("crawled_at") or "")):
            best, best_dir = data, child
    return best, best_dir


def _clean_font(raw: str) -> str:
    """'__nanumMyeongjo_f09974' -> 'Nanum Myeongjo'; 'Lato, regular weight' -> 'Lato'."""
    for part in str(raw or "").split(","):
        f = part.strip().strip("'\"").strip()
        if not f or "fallback" in f.lower() or f.lower() in ("serif", "sans-serif", "inherit", "monospace", "system-ui"):
            continue
        f = re.sub(r"^_+", "", f)
        f = re.sub(r"_[0-9a-f]{5,8}$", "", f)
        f = f.replace("_", " ")
        f = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", f)
        f = " ".join(w[:1].upper() + w[1:] for w in f.split())
        if 1 < len(f) <= 48:
            return f
    return ""


_SERIF_HINTS = ("serif", "georgia", "times", "garamond", "playfair", "lora", "merriweather", "myeongjo", "baskerville",
                "didot", "bodoni", "caslon", "cormorant", "libre", "crimson", "dm serif", "fraunces", "spectral",
                "noto serif", "pt serif", "source serif", "canela", "tiempos", "freight")


def _font_stack(name: str, raw_hint: str = "") -> str:
    hint = f"{name} {raw_hint}".lower()
    serif = "sans" not in hint and any(h in hint for h in _SERIF_HINTS)
    fallback = "Georgia, 'Times New Roman', Times, serif" if serif else \
        "'Helvetica Neue', Helvetica, Arial, sans-serif"
    if not name:
        return fallback
    first = name if re.fullmatch(r"[A-Za-z0-9-]+", name) else f"'{name}'"
    if name.lower() in fallback.lower():
        return fallback
    return f"{first}, {fallback}"


def _role_pick(colors: list[dict], *patterns: str, avoid: str = r"warning|error|alert only") -> dict | None:
    for pat in patterns:
        for c in colors:
            role = f"{c.get('role') or ''} {c.get('name') or ''}"
            if re.search(pat, role, re.I) and not re.search(avoid, role, re.I) and _hex(c.get("hex")):
                return c
    return None


def _kit_colors(gl: dict, theme: dict, manifest: dict | None) -> tuple[dict, dict]:
    colors = [c for c in (gl.get("colors") or []) if _hex(c.get("hex"))]
    out: dict = {"primary": "", "secondary": "", "background": "", "surface": "", "ink": "", "border": "",
                 "palette": []}
    src: dict = {}
    from_guidelines = bool((brand_brain._read_text(_KIT_ROOT[0], "brand-guidelines.md") if _KIT_ROOT else ""))
    gsrc = "brand_brain/brand-guidelines.md (Color Palette)" if from_guidelines else "brand_theme.json"
    if colors:
        pick = {
            "primary": _role_pick(colors, r"\bprimary\b", r"\bcta\b|button", r"trust anchor|theme", r"accent"),
            "background": _role_pick(colors, r"background|page|canvas"),
            "ink": _role_pick(colors, r"^\W*body text", r"body text", r"\btext\b", r"\bink\b",
                              avoid=r"warning|error|alert only|never body|never text|not body"),
            "surface": _role_pick(colors, r"surface|card|paper"),
            "border": _role_pick(colors, r"border|divider|line"),
        }
        prim = pick["primary"]
        sec = _role_pick([c for c in colors if c is not prim], r"signature", r"\bsecondary\b", r"highlight|accent")
        pick["secondary"] = sec
        for k, c in pick.items():
            if c:
                out[k] = _hex(c["hex"])
                src[k] = f"{gsrc}: {c.get('name') or c['hex']}"
        out["palette"] = [{"name": _clean(c.get("name")), "hex": _hex(c["hex"]), "role": _clean(c.get("role"))}
                          for c in colors]
        src["palette"] = gsrc
    theme_map = (("primary", "accent"), ("secondary", "deep"), ("ink", "ink"), ("background", "page"),
                 ("surface", "paper"), ("border", "line"))
    for k, tk in theme_map:
        if not out[k] and _hex(theme.get(tk)):
            out[k] = _hex(theme[tk])
            src[k] = f"brand_theme.json ({tk})"
    tokens = (manifest or {}).get("design_tokens") or {}
    snap_map = (("primary", "accent_colors"), ("background", "backgrounds"), ("ink", "text_colors"))
    for k, tk in snap_map:
        vals = [v for v in (tokens.get(tk) or []) if _hex(v)]
        if not out[k] and vals:
            out[k] = _hex(vals[0])
            src[k] = f"site snapshot CSS ({tk})"
    if not out["secondary"]:
        extra = [h for h in (tokens.get("accent_colors") or []) if _hex(h) and _hex(h) != out["primary"]]
        if extra:
            out["secondary"] = _hex(extra[0])
            src["secondary"] = "site snapshot CSS (accent_colors)"
    return out, src


_KIT_ROOT: list[Path] = []


def _logo(root: Path, bb_json: dict, manifest: dict | None, snap_dir: Path | None) -> tuple[dict, str]:
    ident = bb_json.get("identity") or {}
    for key in ("logo_url", "logo"):
        for holder in (ident, bb_json.get("creative") or {}):
            v = str(holder.get(key) or "").strip()
            if v.startswith("http"):
                return {"url": v, "local_path": "", "preview_url": v, "format": Path(urllib.parse.urlsplit(v).path).suffix.lstrip(".").lower(),
                        "public": True}, f"brand_brain.json ({key})"
    for cand in ("logo.png", "logo.jpg", "logo.jpeg", "logo.webp", "logo.svg"):
        p = Path(root) / cand
        if p.is_file():
            fmt = p.suffix.lstrip(".").lower()
            logo = {"url": "", "local_path": cand, "preview_url": "/api/brand/logo", "format": fmt, "public": False}
            if fmt in ("png", "jpg", "jpeg"):
                return logo, f"{cand} in the brand folder"
            local_svg = (logo, f"{cand} in the brand folder")
            break
    else:
        local_svg = None
    # A public logo from the site snapshot (og:image with 'logo' in its name)
    if manifest and snap_dir:
        pages = manifest.get("pages") or []
        home = next((p for p in pages if p.get("page_type") == "homepage"), pages[0] if pages else None)
        raw = _read_text(snap_dir / str((home or {}).get("html_file") or "")) if home else ""
        for m in re.finditer(r"""<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']""", raw, re.I):
            u = m.group(1).strip()
            if "logo" in u.lower() and u.startswith("http"):
                return {"url": u, "local_path": local_svg[0]["local_path"] if local_svg else "", "preview_url": u,
                        "format": Path(urllib.parse.urlsplit(u).path).suffix.lstrip(".").lower(), "public": True}, \
                    "site snapshot (og:image)"
    if local_svg:
        return local_svg
    return {}, ""


def _parse_address(root: Path) -> tuple[str, str]:
    for fname in ("brand-guidelines.md", "01_identity.md"):
        txt = _read_text(Path(root) / "brand_brain" / fname)
        m = re.search(r"(?im)^\s*[-*|]?\s*\**(?:registered |business |store |postal |mailing )?address\**\s*[:|]\s*(.+?)\s*\|?\s*$", txt)
        if m:
            val = _clean(re.split(r"\s\|\s", m.group(1))[0])
            if val and not _is_placeholder(val) and len(val) >= 10:
                return val, f"brand_brain/{fname}"
    return "", ""


def _jurisdiction(bb_json: dict) -> tuple[str, str, str]:
    ident = bb_json.get("identity") or {}
    market = str(ident.get("market") or "").lower()
    country = str(ident.get("country") or ident.get("market_country") or "").strip().lower()
    if market.startswith("india") or country in ("in", "india"):
        return "IN", market or country, "brand_brain.json identity.market" if market else "brand_brain.json identity.country"
    if country in ("us", "usa", "united states"):
        return "US", country, "brand_brain.json identity.country"
    if country in ("uk", "gb", "united kingdom", "great britain"):
        return "UK", country, "brand_brain.json identity.country"
    if country in ("eu", "europe") or market.startswith("eu"):
        return "EU", market or country, "brand_brain.json identity"
    if market.startswith("us"):
        return "US", market, "brand_brain.json identity.market"
    return "global", market, ("brand_brain.json identity.market" if market else "")


def _list_like_banned(donts: list[str]) -> list[str]:
    out: list[str] = []
    for line in donts:
        s = _clean(line)
        if ":" in s or len(s) > 200:
            continue
        parts = [p.strip(" .\"'") for p in s.split(",") if p.strip(" .\"'")]
        if len(parts) >= 3 and all(1 <= len(p.split()) <= 3 for p in parts):
            out.extend(parts)
    return out


def _usable_line(text, title: str = "") -> bool:
    """A product line fit for copy: not a placeholder, no prices or COD notes, not just the product name again."""
    s = _clean(text)
    if not s or _is_placeholder(s) or len(s.split()) < 4:
        return False
    if _PRICE_RE.search(s) or re.search(r"(?i)\b(cod|prepaid|core catalog item|sku|mrp)\b", s):
        return False
    if re.match(r"(?i)^(lead|show|use|focus|position|frame|emphasi[sz]e|highlight|avoid|talk|sell|pitch|mention|answer|explain|address|keep|make|write|open|start|tell|offer|push|test)", s):
        return False   # an instruction to the writer, not a line for customers
    if title and _match_score(s, title) >= 0.75 and len(s.split()) <= len(str(title).split()) + 3:
        return False
    return True


_PAYMENT_TERMS_RE = re.compile(r"(?i)\b(emi|instal+ments?|pay later|bnpl|cod|cash on delivery|down payment|"
                               r"part payment)\b")
_SALES_PHRASE_RE = re.compile(r"(?i)^\s*(buy|shop|order|get|purchase)\b")


def _auto_offers(kit: dict) -> list[dict]:
    """Offers the engine may pick on its own: real discounts or gifts, never payment terms such as EMI or COD.

    Payment terms stay listed, so the owner can still choose one by hand."""
    return [o for o in kit.get("offers") or [] if not _PAYMENT_TERMS_RE.search(str(o.get("text") or ""))]


def _headline_phrase(kit: dict) -> str:
    """The first Key Phrase that reads like a headline, not a search title such as 'Buy handmade jewellery'."""
    for p in kit.get("key_phrases") or []:
        s = _clean(p)
        if s and not _SALES_PHRASE_RE.match(s) and len(s.split()) <= 12:
            return s
    return ""


def _offer_like(text: str) -> bool:
    s = text.lower()
    if re.search(r"\b(none|not on|unknown|confirm|missing|do not|never|no shipping fee on|exist as)\b", s):
        return False
    return bool(re.search(r"\b(off|save|saves|free|discount|gift|bundle|cashback|emi|bogo)\b|%", s))


def _store_catalog(root: Path) -> list[dict]:
    """Store product rows (real titles, urls, prices): Meta catalog export, then site catalog pages."""
    rows: list[dict] = []
    path = Path(root) / "meta" / "catalog_products.csv"
    if path.is_file():
        try:
            with path.open(encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    name = _clean(r.get("name"))
                    url = _strip_query(r.get("url") or "")
                    if not name or not url:
                        continue
                    raw_price = str(r.get("price") or "")
                    amt = re.search(r"amount'?\"?\s*:\s*'?\"?([\d.]+)", raw_price)
                    cur = re.search(r"currency'?\"?\s*:\s*'?\"?([A-Z]{3})", raw_price)
                    num = float(amt.group(1)) if amt else _price_num(raw_price)
                    rows.append({"title": name, "url": url, "price_num": num if num else None,
                                 "currency": cur.group(1) if cur else "",
                                 "available": str(r.get("availability") or "").lower() != "out of stock",
                                 "source": "meta/catalog_products.csv (store catalog)"})
        except (OSError, csv.Error):
            pass
    site = _read_json(Path(root) / "playbooks" / "site_catalog.json", {})
    for p in (site.get("pages") if isinstance(site, dict) else None) or []:
        if not isinstance(p, dict):
            continue
        url = _strip_query(p.get("url") or "")
        if "/products/" in url and p.get("title"):
            rows.append({"title": _clean(p["title"]), "url": url, "price_num": None, "currency": "",
                         "available": True, "source": "playbooks/site_catalog.json"})
    return rows


def _asset_groups(root: Path) -> list[dict]:
    idx = brand_brain.sync_assets_index(root)
    groups = []
    for g in idx.get("products") or []:
        imgs = [i for i in g.get("images") or [] if str(i.get("ext") or "").lower() in
                ("jpg", "jpeg", "png", "gif", "webp")]
        if not imgs:
            continue
        imgs.sort(key=lambda i: (0 if str(i.get("ext")).lower() in ("jpg", "jpeg", "png") else 1, i.get("path") or ""))
        groups.append({"name": g.get("name") or "", "images": imgs})
    return groups


def _image_for(title: str, groups: list[dict]) -> dict | None:
    best, score = None, 0.0
    for g in groups:
        if g["name"] == "Brand & General":
            continue
        sc = _match_score(title, g["name"])
        if sc > score:
            best, score = g, sc
    if not best or score < 0.6:
        return None
    im = best["images"][0]
    rel = str(im.get("path") or "")
    return {"url": "", "local_path": f"brand_brain/assets/{rel}",
            "preview_url": f"/api/desk/brandbrain/asset?path={urllib.parse.quote(rel)}",
            "format": str(im.get("ext") or "").lower(), "public": False, "alt": title,
            "source": f"brand_brain/assets/{best['name']}"}


def get_brand_kit(root: Path) -> dict:
    """Brand truth for emails and messages. Every field says where it came from; missing fields stay empty."""
    root = Path(root)
    _KIT_ROOT[:] = [root]
    gl = brand_brain.parse_brand_guidelines(root)
    prod = brand_brain.parse_products(root)
    avatars = brand_brain.parse_avatars(root)
    bb_json = _read_json(root / "brand_brain.json", {})
    bb_json = bb_json if isinstance(bb_json, dict) else {}
    theme = _read_json(root / "brand_theme.json", {})
    theme = theme if isinstance(theme, dict) else {}
    ident = bb_json.get("identity") or {}
    manifest, snap_dir = _latest_snapshot(root)
    sources: dict = {}

    has_guidelines = bool(_read_text(root / "brand_brain" / "brand-guidelines.md").strip())
    name = _clean(gl.get("brand_name") if has_guidelines else (ident.get("name") or gl.get("brand_name")))
    sources["name"] = "brand_brain/brand-guidelines.md" if has_guidelines else "brand_brain.json identity.name"

    # Store url
    store_url, src = "", ""
    for cand, s in ((gl.get("store_url"), "brand_brain/brand-guidelines.md (Website)"),
                    ((_read_json(root / "playbooks" / "website_context.json", {}) or {}).get("url"),
                     "playbooks/website_context.json"),
                    ((manifest or {}).get("store_url"), "site snapshot"),
                    (ident.get("store_domain"), "brand_brain.json identity.store_domain")):
        c = _clean(cand)
        if c and not _is_placeholder(c):
            c = c if c.startswith("http") else f"https://{c}"
            if _host(c):
                store_url, src = c.rstrip("/"), s
                break
    sources["store_url"] = src

    colors, color_src = _kit_colors(gl, theme, manifest)
    sources["colors"] = color_src

    typo = gl.get("typography") or {}
    tokens = (manifest or {}).get("design_tokens") or {}
    fonts = {"heading": "", "body": "", "heading_stack": "", "body_stack": ""}
    font_src: dict = {}
    for key, labels, tkey, snapkey in (("heading", ("Headings", "Display", "Primary", "Heading"), "heading_font", "heading_font"),
                                       ("body", ("Body", "UI", "Text"), "body_font", "body_font")):
        raw = next((typo[k] for k in labels if typo.get(k)), "")
        if raw:
            fonts[key] = _clean_font(_clean(raw))
            font_src[key] = "brand_brain/brand-guidelines.md (Typography)"
            fonts[f"{key}_stack"] = _font_stack(fonts[key], _clean(raw))
        elif theme.get(tkey):
            fonts[key] = _clean_font(theme[tkey])
            font_src[key] = f"brand_theme.json ({tkey})"
            fonts[f"{key}_stack"] = _font_stack(fonts[key])
        elif tokens.get(snapkey):
            fonts[key] = _clean_font(tokens[snapkey])
            font_src[key] = "site snapshot CSS"
            fonts[f"{key}_stack"] = _font_stack(fonts[key], str(tokens.get("fonts") or ""))
    if fonts["heading"] and not fonts["heading_stack"]:
        fonts["heading_stack"] = _font_stack(fonts["heading"])
    sources["fonts"] = font_src

    logo, logo_src = _logo(root, bb_json, manifest, snap_dir)
    if logo:
        logo["alt"] = name
    sources["logo"] = logo_src

    voice = gl.get("voice") or {}
    voice_out = {
        "personality": _clean(voice.get("personality") or ""),
        "writes_like": _clean(voice.get("writes_like") or ""),
        "do": [_clean(x) for x in voice.get("dos") or [] if _clean(x)][:10],
        "dont": [_clean(x) for x in voice.get("donts") or [] if _clean(x)][:10],
    }
    sources["voice"] = "brand_brain/brand-guidelines.md (Brand Voice)" if (voice_out["do"] or voice_out["dont"]) else ""

    # Products: Brand Brain catalog first, matched to store rows for real titles, urls and prices
    store_rows = _store_catalog(root)
    groups = _asset_groups(root)
    currency = str(ident.get("currency") or "").upper()
    products: list[dict] = []
    used_urls: set[str] = set()
    for p in prod.get("catalog") or []:
        bb_name = _clean(p.get("name"))
        if not bb_name or _is_placeholder(bb_name):
            continue
        best, sc = None, 0.0
        for r in store_rows:
            s = _match_score(bb_name, r["title"])
            if s > sc or (s == sc and best and len(r["title"]) < len(best["title"])):
                best, sc = r, s
        best = best if sc >= 0.6 else None
        bb_url = _strip_query(_clean(p.get("url")))
        url, url_src = "", ""
        if bb_url and _is_product_url(bb_url):
            url, url_src = bb_url, "brand_brain/products-and-positioning.md"
        elif best:
            url, url_src = best["url"], best["source"]
        if url and url in used_urls:
            continue
        price = _price_text(p.get("price") or "")
        price_src = "brand_brain/products-and-positioning.md" if price else ""
        if not price and best and best.get("price_num"):
            price = _money(best["price_num"], best.get("currency") or currency)
            price_src = best["source"]
        title = best["title"] if best else bb_name
        title_src = best["source"] if best else "brand_brain/products-and-positioning.md"
        if best and len(best["title"]) > 70 and len(bb_name) < len(best["title"]):
            title, title_src = re.sub(r",\s*(cod|prepaid)\b.*$", "", bb_name, flags=re.I), \
                "brand_brain/products-and-positioning.md"
        benefit = next((_first_sentence(x) for x in (p.get("core_benefit"), p.get("what_it_is"))
                        if _usable_line(x, title)), "")
        feats = [f.strip(" .") for f in re.split(r"[,;]\s*", _clean(p.get("key_features") or "")) if f.strip(" .")]
        feats = [f for f in feats if not _is_placeholder(f)][:5]
        img = _image_for(title, groups) or _image_for(bb_name, groups)
        products.append({
            "id": _slug(title, f"product-{len(products) + 1}"), "title": title, "price": price,
            "price_num": _price_num(price) if price else None, "currency": currency, "url": url,
            "image": img, "benefit": benefit, "features": feats,
            "what_it_is": _first_sentence(p.get("what_it_is")) if _usable_line(p.get("what_it_is"), title) else "",
            "sources": {"title": title_src, "price": price_src, "url": url_src,
                        "image": (img or {}).get("source", ""), "details": "brand_brain/products-and-positioning.md"},
        })
        if url:
            used_urls.add(url)
    for r in store_rows:
        if len(products) >= 24:
            break
        if r["url"] in used_urls or any(_match_score(r["title"], x["title"]) >= 0.8 for x in products):
            continue
        if r.get("price_num") == 0:
            continue
        img = _image_for(r["title"], groups)
        price = _money(r["price_num"], r.get("currency") or currency) if r.get("price_num") else ""
        products.append({"id": _slug(r["title"], f"product-{len(products) + 1}"), "title": r["title"],
                         "price": price, "price_num": r.get("price_num"), "currency": r.get("currency") or currency,
                         "url": r["url"], "image": img, "benefit": "", "features": [], "what_it_is": "",
                         "sources": {"title": r["source"], "price": r["source"] if price else "", "url": r["source"],
                                     "image": (img or {}).get("source", ""), "details": ""}})
        used_urls.add(r["url"])
    seen_ids: set[str] = set()
    for p in products:
        base, n = p["id"], 2
        while p["id"] in seen_ids:
            p["id"] = f"{base}-{n}"
            n += 1
        seen_ids.add(p["id"])
    hero_name = _clean(prod.get("hero_product"))
    hero_id = ""
    if hero_name and products:
        scored = sorted(products, key=lambda x: -_match_score(hero_name, x["title"]))
        if _match_score(hero_name, scored[0]["title"]) >= 0.5:
            hero_id = scored[0]["id"]
    if not hero_id and products:
        hero_id = products[0]["id"]
    sources["products"] = "brand_brain/products-and-positioning.md, store catalog, brand_brain/assets"

    offers = []
    for raw in prod.get("bundles_offers") or []:
        label, text = _strip_label(raw)
        if not text or re.match(r"(?i)^(what it is|positioning|note|notes|never allowed|rules?|policy)$", label):
            continue
        sents = re.findall(r"[^.!?]+[.!?]", text) or [text]
        short = " ".join(s.strip() for s in sents[:2]).strip()
        if not _offer_like(short):
            continue
        short = re.sub(r"\s*\"[^\"]*\"\s*$", "", short).strip()
        offers.append({"id": f"offer-{len(offers) + 1}", "label": label, "text": short,
                       "source": "brand_brain/products-and-positioning.md (Bundles & Offers)"})
    sources["offers"] = "brand_brain/products-and-positioning.md (Bundles & Offers)" if offers else ""

    proof = []
    for av in avatars:
        if not av.get("grounded"):
            continue
        for q in av.get("quotes") or []:
            cq = _clean(q)
            m = re.match(r'^["\u201c](.+?)["\u201d]\s*\(([^)]+)\)\s*$', cq)
            if m:
                author = re.sub(r",\s*(?:verified|google|trustpilot|amazon)[^,]*$", "", m.group(2), flags=re.I).strip()
                proof.append({"quote": m.group(1).strip(), "author": author,
                              "source": f"brand_brain/customer-avatars.md ({_clean(av.get('name'))})"})
    sources["proof"] = "brand_brain/customer-avatars.md (Grounded In)" if proof else ""

    address, addr_src = _parse_address(root)
    sources["address"] = addr_src

    creative = bb_json.get("creative") or {}
    banned_words, banned_claims = brand_grounding._extract_banned_words(
        voice.get("donts") or [], gl.get("guardrails") or [], bb_json)
    banned_words = list(dict.fromkeys([*banned_words, *_list_like_banned(voice.get("donts") or []),
                                       *[_clean(w) for w in creative.get("banned_words") or []]]))
    banned_words = [w for w in banned_words if w and len(w) <= 40][:40]
    sources["banned_words"] = "brand_brain/brand-guidelines.md (Voice Don'ts, Guardrails), brand_brain.json" \
        if (banned_words or banned_claims) else ""

    jur, market, jur_src = _jurisdiction(bb_json)
    sources["jurisdiction"] = jur_src or "default (no market in the brand files)"
    usps = [_first_sentence(u, 28) for u in gl.get("usps") or [] if _clean(u) and not _is_placeholder(u)][:6]
    phrases = [_quoted_or_plain(p) for p in gl.get("key_phrases") or [] if _clean(p)]
    phrases = [p for p in phrases if 3 <= len(p) <= 90][:8]
    objections = []
    for av in avatars:
        for o in av.get("objections") or []:
            q, a = _clean(o.get("objection")).strip('"'), _clean(o.get("rebuttal"))
            if q and a and not _is_placeholder(a) and not re.match(
                    r"(?i)^(answer|lead|explain|address|mention|highlight|point to|show them|tell them|offer)\b", a):
                objections.append({"q": q if q.endswith("?") else q + "?", "a": _sentence(a),
                                   "source": f"brand_brain/customer-avatars.md ({_clean(av.get('name'))})"})
    pains = [_sentence(pp) for av in avatars for pp in av.get("pain_points") or [] if _clean(pp)][:4]

    kit = {
        "name": name,
        "store_url": store_url,
        "logo": logo,
        "colors": colors,
        "fonts": fonts,
        "voice": voice_out,
        "products": products,
        "hero_product_id": hero_id,
        "offers": offers,
        "proof": proof,
        "address": address,
        "banned_words": banned_words,
        "banned_claims": [_clean(c) for c in banned_claims if _clean(c)][:30],
        "category": _clean(ident.get("category") or gl.get("category") or "")[:120],
        "currency": currency,
        "market": market,
        "jurisdiction": jur,
        "story": _first_sentence(gl.get("elevator_pitch") or gl.get("story") or gl.get("mission") or "", 40),
        "usps": usps,
        "key_phrases": phrases,
        "objections": objections[:6],
        "pain_points": pains,
        "sources": sources,
        "options": _options(),
    }
    for k in ("story",):
        sources[k] = "brand_brain/brand-guidelines.md (Brand Overview)" if kit[k] else ""
    sources["usps"] = "brand_brain/brand-guidelines.md (Unique Selling Propositions)" if usps else ""
    sources["key_phrases"] = "brand_brain/brand-guidelines.md (Key Phrases)" if phrases else ""
    sources["objections"] = "brand_brain/customer-avatars.md (What Almost Stops Them)" if objections else ""
    _KIT_ROOT.clear()
    return _clean_obj(kit)


# ------------------------------------------------------------------ grounding and copy checks

def _grounding(root: Path, kit: dict, product_name: str | None = None) -> dict:
    try:
        g = brand_grounding.build_grounding_packet(root, product_name=product_name)
    except Exception:
        g = {"brand_name": kit.get("name"), "voice_fingerprint": {}}
    vf = dict(g.get("voice_fingerprint") or {})
    vf["banned_words"] = list(dict.fromkeys([*(vf.get("banned_words") or []), *kit.get("banned_words", [])]))
    vf["banned_claims"] = list(dict.fromkeys([*(vf.get("banned_claims") or []), *kit.get("banned_claims", [])]))
    g["voice_fingerprint"] = vf
    return g


def _min_grounding(email_or_msg: dict) -> dict:
    gr = (email_or_msg or {}).get("grounding") or {}
    return {"brand_name": gr.get("brand_name") or "",
            "voice_fingerprint": {"banned_words": gr.get("banned_words") or [],
                                  "banned_claims": gr.get("banned_claims") or []}}


def _polish(text: str, grounding: dict | None) -> str:
    """clean_slop_copy on one generated field. Klaviyo tags are kept exactly as written."""
    raw = brand_brain.strip_em_dashes(str(text or "")).strip()
    if not raw:
        return ""
    tags: list[str] = []

    def keep(m: re.Match) -> str:
        tags.append(m.group(0))
        return f"KTAG{len(tags) - 1}X"

    masked = re.sub(r"\{\{.*?\}\}|\{%.*?%\}|\{#var#\}", keep, raw)
    cleaned, _ = brand_grounding.clean_slop_copy(masked, grounding)
    for i, t in enumerate(tags):
        cleaned = cleaned.replace(f"KTAG{i}X", t)
    return cleaned.strip()


# ------------------------------------------------------------------ design tokens for the email

def _design(kit: dict, art: str = "") -> dict:
    c = kit.get("colors") or {}
    bg = _hex(c.get("background")) or "#F6F5F2"
    if _lum(bg) < 0.6:          # a dark page color is kept for blocks; the email canvas stays light
        bg = "#F6F5F2"
    card = "#FFFFFF"
    if _hex(c.get("surface")) and _lum(c["surface"]) > 0.75:
        card = "#FFFFFF" if _contrast(_hex(c["surface"]), bg) < 1.05 else "#FFFFFF"
    ink = _hex(c.get("ink")) or "#1F2328"
    if _contrast(ink, card) < 7:
        ink = "#1F2328" if _contrast("#1F2328", card) > _contrast(ink, card) else ink
    primary = _hex(c.get("primary")) or ink
    secondary = _hex(c.get("secondary")) or ""
    strong = [x for x in (primary, secondary, ink) if x]
    block = next((x for x in strong if _contrast(x, "#FFFFFF") >= 4.5 and x != ink), "") or \
        next((x for x in strong if _contrast(x, "#FFFFFF") >= 4.5), ink)
    block_text = _best_text(block, [bg, "#FFFFFF", ink])
    button = primary
    if _contrast(button, card) < 1.6 and secondary:
        button = secondary
    button_text = _best_text(button, ["#FFFFFF", ink, "#111111"])
    highlight = next((x for x in (secondary, primary) if x and _contrast(x, card) >= 3.0), block)
    on_block_accent = next((x for x in (primary, secondary) if x and x != block and _contrast(x, block) >= 3.0), block_text)
    muted = _mix(ink, card, 0.38)
    line = _hex(c.get("border")) or _mix(ink, card, 0.86)
    tint = _mix(primary if _saturation(primary) > 0.15 else (secondary or primary), "#FFFFFF", 0.9)
    fonts = kit.get("fonts") or {}
    head = fonts.get("heading_stack") or "Georgia, 'Times New Roman', Times, serif"
    body = fonts.get("body_stack") or "'Helvetica Neue', Helvetica, Arial, sans-serif"
    art = str(art or "")
    d = {"bg": bg, "card": card, "ink": ink, "muted": muted, "line": line, "button": button,
         "button_text": button_text, "block": block, "block_text": block_text, "highlight": highlight,
         "on_block_accent": on_block_accent, "tint": tint, "head": head, "body": body, "h1": 34, "h1_lh": 40,
         "hero_on_block": art in ("bold_color_block", "dark_premium", "flat_urgent"), "art": art,
         "letter": art == "warm_founder"}
    if art == "dark_premium":
        d["block"] = ink if _lum(ink) < 0.05 else "#141414"
        d["block_text"] = _best_text(d["block"], ["#FFFFFF", bg])
        d["on_block_accent"] = next((x for x in (primary, secondary) if x and _contrast(x, d["block"]) >= 3.0), d["block_text"])
    if art in ("bold_color_block", "flat_urgent", "playful_pop"):
        d["h1"], d["h1_lh"] = 40, 44
    if art == "warm_founder":
        d["h1"], d["h1_lh"] = 26, 32
    return d


def _e(s) -> str:
    return _html.escape(str(s or ""), quote=True)


def _url_ok(u: str) -> str:
    u = str(u or "").strip()
    if u.startswith(("https://", "http://", "mailto:", "{{", "{%", "/")):
        return u
    return ""


def _img_src(img: dict | None) -> str:
    if not img:
        return ""
    return str(img.get("url") or img.get("preview_url") or "")


def _button(label: str, url: str, d: dict, *, align: str = "left", full: bool = False) -> str:
    label, url = _e(label), _e(_url_ok(url) or "#")
    width = ' width="100%"' if full else ""
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="{align}"{width} '
            f'style="border-collapse:separate;margin:0;"><tr><td align="center" bgcolor="{d["button"]}" '
            f'data-cta="primary" style="border-radius:6px;background-color:{d["button"]};mso-padding-alt:15px 30px;">'
            f'<a href="{url}" target="_blank" class="btn" style="display:inline-block;padding:15px 30px;'
            f'font-family:{_e(d["body"])};font-size:16px;line-height:20px;font-weight:bold;color:{d["button_text"]};'
            f'text-decoration:none;border-radius:6px;letter-spacing:0.3px;">{label}</a></td></tr></table>')


def _img_tag(img: dict | None, width: int, d: dict, alt_fallback: str = "", *, cls: str = "img-full",
             radius: int = 0) -> str:
    src = _img_src(img)
    if not src:
        return ""
    alt = _e((img or {}).get("alt") or alt_fallback)
    return (f'<img src="{_e(src)}" width="{width}" alt="{alt}" class="{cls}" style="display:block;width:100%;'
            f'max-width:{width}px;height:auto;border:0;outline:none;text-decoration:none;border-radius:{radius}px;'
            f'background-color:{d["tint"]};color:{d["ink"]};font-family:{_e(d["body"])};font-size:14px;">')


def _p(text: str, d: dict, *, size: int = 16, lh: int = 26, color: str | None = None, extra: str = "") -> str:
    color = color or d["ink"]
    body = "<br>".join(_e(x) for x in str(text or "").split("\n"))
    return (f'<p class="dm-text" style="margin:0 0 16px 0;font-family:{_e(d["body"])};font-size:{size}px;'
            f'line-height:{lh}px;color:{color};{extra}">{body}</p>')


def _eyebrow(text: str, d: dict, color: str | None = None) -> str:
    if not text:
        return ""
    return (f'<p style="margin:0 0 12px 0;font-family:{_e(d["body"])};font-size:12px;line-height:16px;'
            f'font-weight:bold;letter-spacing:2px;text-transform:uppercase;color:{color or d["highlight"]};">'
            f'{_e(text)}</p>')


def _h(text: str, d: dict, level: int = 1, color: str | None = None, align: str = "left") -> str:
    size, lh = (d["h1"], d["h1_lh"]) if level == 1 else ((24, 30) if level == 2 else (19, 25))
    tag = "h1" if level == 1 else ("h2" if level == 2 else "h3")
    cls = "h1 dm-text" if level == 1 else "dm-text"
    return (f'<{tag} class="{cls}" style="margin:0 0 14px 0;font-family:{_e(d["head"])};font-size:{size}px;'
            f'line-height:{lh}px;font-weight:bold;color:{color or d["ink"]};text-align:{align};'
            f'mso-line-height-rule:exactly;">{_e(text)}</{tag}>')


def _row(inner: str, d: dict, *, bg: str | None = None, pad: str = "32px 40px", cls: str = "dm-card") -> str:
    bg = bg or d["card"]
    return (f'<tr><td class="px {cls}" bgcolor="{bg}" style="background-color:{bg};padding:{pad};">{inner}</td></tr>')


def _module_html(m: dict, d: dict, email: dict) -> str:
    t = m.get("type")
    if t == "header":
        logo = m.get("logo") or {}
        link = _e(_url_ok(m.get("link")) or "#")
        if _img_src(logo) and str(logo.get("format") or "").lower() not in ("svg",):
            # The plate is see-through in light mode and turns white in dark mode, so a dark logo stays readable.
            inner = (f'<table role="presentation" align="center" cellpadding="0" cellspacing="0" border="0" '
                     f'style="margin:0 auto;"><tr><td class="logo-plate" style="padding:0;border-radius:8px;">'
                     f'<a href="{link}" target="_blank" style="text-decoration:none;"><img src="{_e(_img_src(logo))}" '
                     f'width="140" alt="{_e(m.get("logo_alt") or logo.get("alt") or "")}" style="display:block;'
                     f'width:140px;max-width:140px;height:auto;border:0;margin:0 auto;color:{d["ink"]};'
                     f'font-family:{_e(d["head"])};font-size:22px;"></a></td></tr></table>')
        else:
            inner = (f'<a href="{link}" target="_blank" style="text-decoration:none;font-family:{_e(d["head"])};'
                     f'font-size:24px;line-height:28px;font-weight:bold;letter-spacing:1px;color:{d["block"]};" '
                     f'class="dm-text">{_e(m.get("logo_alt") or m.get("brand_name") or "")}</a>')
        nav = ""
        links = [x for x in m.get("nav_links") or [] if isinstance(x, dict) and x.get("label")][:3]
        if links:
            nav = '<p style="margin:14px 0 0 0;">' + "&nbsp;&nbsp;&middot;&nbsp;&nbsp;".join(
                f'<a href="{_e(_url_ok(x.get("url")) or "#")}" target="_blank" style="font-family:{_e(d["body"])};'
                f'font-size:13px;color:{d["muted"]};text-decoration:none;" class="dm-muted">{_e(x["label"])}</a>'
                for x in links) + "</p>"
        bar = (f'<tr><td height="6" bgcolor="{d["block"]}" style="height:6px;line-height:6px;font-size:6px;'
               f'background-color:{d["block"]};">&nbsp;</td></tr>')
        return bar + _row(f'<div style="text-align:center;">{inner}{nav}</div>', d, pad="26px 40px 22px 40px")
    if t == "hero":
        img = _img_tag(m.get("image"), 600, d, m.get("image_alt") or m.get("headline") or "")
        on_block = d["hero_on_block"]
        bg = d["block"] if on_block else d["card"]
        txt = d["block_text"] if on_block else d["ink"]
        eyebrow_color = d["on_block_accent"] if on_block else d["highlight"]
        inner = _eyebrow(m.get("eyebrow") or "", d, eyebrow_color) + _h(m.get("headline") or "", d, 1, txt)
        if m.get("subhead"):
            inner += _p(m["subhead"], d, size=17, lh=27, color=txt)
        if m.get("cta_label"):
            inner += '<div style="height:8px;line-height:8px;font-size:8px;">&nbsp;</div>' + \
                _button(m["cta_label"], m.get("cta_url") or "", d)
        out = ""
        if img:
            out += f'<tr><td class="dm-card" bgcolor="{bg}" style="background-color:{bg};padding:0;">{img}</td></tr>'
        out += _row(inner, d, bg=bg, pad="36px 40px 36px 40px", cls="" if on_block else "dm-card")
        return out
    if t == "text":
        inner = (_h(m["heading"], d, 2) if m.get("heading") else "")
        for para in [x for x in str(m.get("body") or "").split("\n\n") if x.strip()]:
            inner += _p(para.strip(), d)
        return _row(inner, d, pad="28px 40px 12px 40px")
    if t == "product_feature":
        img = _img_tag(m.get("image"), 260, d, m.get("image_alt") or m.get("title") or "", cls="img-full", radius=8)
        price = (f'<p style="margin:0 0 18px 0;font-family:{_e(d["body"])};font-size:18px;line-height:24px;'
                 f'font-weight:bold;color:{d["highlight"]};">{_e(m["price"])}</p>') if m.get("price") else ""
        text_col = (_eyebrow(m.get("eyebrow") or "", d) + _h(m.get("title") or "", d, 3) +
                    (_p(m["line"], d, size=15, lh=24) if m.get("line") else "") + price +
                    (_button(m.get("cta_label") or "View product", m.get("cta_url") or "", d)
                     if m.get("cta_label") else ""))
        if img:
            inner = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                     f'<td class="col" width="260" valign="top" style="width:260px;padding:0 24px 0 0;">{img}</td>'
                     f'<td class="col col-pad" valign="middle" style="padding:0;">{text_col}</td></tr></table>')
        else:
            inner = text_col
        return _row(inner, d, bg=d["card"], pad="28px 40px")
    if t == "product_grid":
        items = [x for x in m.get("items") or [] if isinstance(x, dict)][: int(m.get("columns") or 3) * 2]
        if not items:
            return ""
        cols = max(2, min(3, int(m.get("columns") or (3 if len(items) >= 3 else 2))))
        width = (520 - 16 * (cols - 1)) // cols
        cells, rows = [], []
        for i, it in enumerate(items):
            img = _img_tag(it.get("image"), width, d, it.get("title") or "", radius=6)
            cell = (f'<td class="col" width="{width}" valign="top" style="width:{width}px;padding:0 0 20px 0;">'
                    f'<a href="{_e(_url_ok(it.get("url")) or "#")}" target="_blank" style="text-decoration:none;">'
                    f'{img}<p class="dm-text" style="margin:10px 0 4px 0;font-family:{_e(d["body"])};font-size:14px;'
                    f'line-height:20px;font-weight:bold;color:{d["ink"]};">{_e(it.get("title"))}</p>'
                    + (f'<p style="margin:0;font-family:{_e(d["body"])};font-size:14px;line-height:20px;'
                       f'color:{d["highlight"]};">{_e(it.get("price"))}</p>' if it.get("price") else "")
                    + "</a></td>")
            cells.append(cell)
            if len(cells) == cols or i == len(items) - 1:
                gap = '<td class="gap" width="16" style="width:16px;font-size:1px;">&nbsp;</td>'
                rows.append("<tr>" + gap.join(cells) + "</tr>")
                cells = []
        inner = (_h(m["heading"], d, 2) if m.get("heading") else "") + \
            ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">' + "".join(rows)
             + "</table>")
        return _row(inner, d, pad="28px 40px 12px 40px")
    if t == "proof":
        items = [x for x in m.get("items") or [] if isinstance(x, dict) and x.get("quote")][:3]
        if not items:
            return ""
        inner = _eyebrow(m.get("heading") or "", d, d["on_block_accent"])
        for i, it in enumerate(items):
            size, lh = (22, 32) if i == 0 else (17, 27)
            inner += (f'<p style="margin:0 0 10px 0;font-family:{_e(d["head"])};font-size:{size}px;line-height:{lh}px;'
                      f'font-style:italic;color:{d["block_text"]};">&ldquo;{_e(it["quote"])}&rdquo;</p>'
                      f'<p style="margin:0 0 {24 if i < len(items) - 1 else 0}px 0;font-family:{_e(d["body"])};'
                      f'font-size:13px;line-height:18px;letter-spacing:1px;text-transform:uppercase;'
                      f'color:{d["on_block_accent"]};">{_e(it.get("author") or "")}</p>')
        return _row(inner, d, bg=d["block"], pad="40px 40px", cls="")
    if t == "offer":
        if not m.get("headline"):
            return ""
        code = ""
        if m.get("code"):
            code = (f'<p style="margin:14px 0 0 0;"><span style="display:inline-block;padding:10px 18px;'
                    f'border:2px dashed {d["block"]};font-family:Consolas,Menlo,monospace;font-size:18px;'
                    f'letter-spacing:2px;font-weight:bold;color:{d["block"]};">{_e(m["code"])}</span></p>')
        terms = _p(m["terms"], d, size=13, lh=20, color=d["muted"], extra="margin-top:12px;") if m.get("terms") else ""
        inner = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                 f'<td bgcolor="{d["tint"]}" style="background-color:{d["tint"]};border-radius:10px;padding:28px 28px;'
                 f'text-align:center;border:1px solid {d["line"]};">'
                 + _eyebrow(m.get("eyebrow") or "", d) + _h(m["headline"], d, 2, d["ink"], "center") + code + terms
                 + "</td></tr></table>")
        return _row(inner, d, pad="20px 40px")
    if t == "steps":
        items = [x for x in m.get("items") or [] if isinstance(x, dict) and (x.get("title") or x.get("body"))][:5]
        if not items:
            return ""
        rows = ""
        for i, it in enumerate(items, 1):
            rows += (f'<tr><td width="44" valign="top" style="width:44px;padding:0 14px 18px 0;">'
                     f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
                     f'<td width="36" height="36" align="center" valign="middle" bgcolor="{d["block"]}" '
                     f'style="width:36px;height:36px;border-radius:18px;background-color:{d["block"]};'
                     f'font-family:{_e(d["head"])};font-size:16px;font-weight:bold;color:{d["block_text"]};">{i}</td>'
                     f'</tr></table></td><td valign="top" style="padding:0 0 18px 0;">'
                     + (f'<p class="dm-text" style="margin:6px 0 4px 0;font-family:{_e(d["body"])};font-size:16px;'
                        f'line-height:22px;font-weight:bold;color:{d["ink"]};">{_e(it.get("title"))}</p>'
                        if it.get("title") else "")
                     + (_p(it["body"], d, size=15, lh=23, color=d["muted"]) if it.get("body") else "")
                     + "</td></tr>")
        inner = (_h(m["heading"], d, 2) if m.get("heading") else "") + \
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{rows}</table>'
        return _row(inner, d, pad="28px 40px 10px 40px")
    if t == "faq":
        items = [x for x in m.get("items") or [] if isinstance(x, dict) and x.get("q")][:5]
        if not items:
            return ""
        inner = _h(m["heading"], d, 2) if m.get("heading") else ""
        for it in items:
            inner += (f'<div style="border-top:1px solid {d["line"]};padding:16px 0 4px 0;">'
                      f'<p class="dm-text" style="margin:0 0 6px 0;font-family:{_e(d["body"])};font-size:16px;'
                      f'line-height:22px;font-weight:bold;color:{d["ink"]};">{_e(it["q"])}</p>'
                      + _p(it.get("a") or "", d, size=15, lh=23, color=d["muted"]) + "</div>")
        return _row(inner, d, pad="28px 40px 12px 40px")
    if t == "founder_note":
        if not m.get("body"):
            return ""
        inner = ""
        for para in [x for x in str(m["body"]).split("\n\n") if x.strip()]:
            inner += _p(para.strip(), d, size=17, lh=28)
        sig = " ".join(x for x in (m.get("signature_name"), m.get("signature_role")) if x)
        if sig:
            inner += (f'<p style="margin:8px 0 0 0;font-family:{_e(d["head"])};font-size:18px;line-height:24px;'
                      f'font-style:italic;color:{d["highlight"]};">{_e(m.get("signature_name") or "")}</p>'
                      + (f'<p class="dm-muted" style="margin:2px 0 0 0;font-family:{_e(d["body"])};font-size:13px;'
                         f'color:{d["muted"]};">{_e(m["signature_role"])}</p>' if m.get("signature_role") else ""))
        return _row(inner, d, pad="32px 40px 20px 40px")
    if t == "cta":
        if not m.get("label"):
            return ""
        note = _p(m["note"], d, size=14, lh=22, color=d["muted"], extra="text-align:center;margin-top:14px;") \
            if m.get("note") else ""
        return _row(f'<div style="text-align:center;">{_button(m["label"], m.get("url") or "", d, align="center")}'
                    f'</div>{note}', d, pad="20px 40px 32px 40px")
    if t == "divider":
        return _row(f'<div style="border-top:1px solid {d["line"]};height:1px;line-height:1px;font-size:1px;">&nbsp;</div>',
                    d, pad="8px 40px")
    if t == "footer":
        bg = d["block"]
        fg = d["block_text"]
        soft = _mix(fg, bg, 0.3)
        links = [x for x in (m.get("category_links") or []) if isinstance(x, dict) and x.get("label")][:4]
        nav = ""
        if links:
            nav = '<p style="margin:0 0 16px 0;">' + "&nbsp;&nbsp;&nbsp;".join(
                f'<a href="{_e(_url_ok(x.get("url")) or "#")}" target="_blank" style="font-family:{_e(d["body"])};'
                f'font-size:13px;color:{fg};text-decoration:underline;">{_e(x["label"])}</a>' for x in links) + "</p>"
        store = (f'<p style="margin:0 0 12px 0;"><a href="{_e(_url_ok(m.get("store_url")) or "#")}" target="_blank" '
                 f'style="font-family:{_e(d["head"])};font-size:18px;color:{fg};text-decoration:none;font-weight:bold;">'
                 f'{_e(m.get("brand_name") or "")}</a></p>')
        small = (f'font-family:{_e(d["body"])};font-size:12px;line-height:19px;color:{soft};margin:0 0 8px 0;')
        reason = f'<p style="{small}">{_e(m.get("reason") or "")}</p>' if m.get("reason") else ""
        addr = f'<p style="{small}">{_e(m.get("address") or "")}</p>'
        unsub = (f'<p style="{small}"><span style="color:{fg};">{m.get("unsubscribe_tag") or "{% unsubscribe %}"}</span>'
                 + (f'&nbsp;&nbsp;|&nbsp;&nbsp;<a href="{_e(m["preferences_link"])}" style="color:{fg};">'
                    f'Email preferences</a>' if m.get("preferences_link") else "") + "</p>")
        inner = f'<div style="text-align:center;">{store}{nav}{reason}{addr}{unsub}</div>'
        return _row(inner, d, bg=bg, pad="36px 40px 40px 40px", cls="")
    return ""


_HEAD_STYLE = """
body{margin:0!important;padding:0!important;width:100%!important;-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;}
table,td{border-collapse:collapse;mso-table-lspace:0pt;mso-table-rspace:0pt;}
img{-ms-interpolation-mode:bicubic;border:0;outline:none;text-decoration:none;}
a[x-apple-data-detectors]{color:inherit!important;text-decoration:none!important;}
@media only screen and (max-width:620px){
 .wrap{width:100%!important;max-width:100%!important;}
 .px{padding-left:22px!important;padding-right:22px!important;}
 .col{display:block!important;width:100%!important;max-width:100%!important;padding:0 0 18px 0!important;}
 .gap{display:none!important;}
 .h1{font-size:28px!important;line-height:34px!important;}
 .img-full{width:100%!important;max-width:100%!important;height:auto!important;}
}
@media (prefers-color-scheme:dark){
 .dm-bg{background-color:#121212!important;}
 .dm-card{background-color:#1C1C1E!important;}
 .dm-text{color:#F2F2F2!important;}
 .dm-muted{color:#B8B8BC!important;}
 .logo-plate{background-color:#FFFFFF!important;padding:8px 14px!important;}
}
[data-ogsc] .logo-plate{background-color:#FFFFFF!important;padding:8px 14px!important;}
[data-ogsc] .dm-bg{background-color:#121212!important;}
[data-ogsc] .dm-card{background-color:#1C1C1E!important;}
[data-ogsc] .dm-text{color:#F2F2F2!important;}
[data-ogsc] .dm-muted{color:#B8B8BC!important;}
"""


def _render_html(email: dict, kit_design: dict | None = None) -> str:
    d = kit_design or email.get("design") or _design({})
    rows = "".join(_module_html(m, d, email) for m in email.get("modules") or [] if isinstance(m, dict))
    pre = _e(email.get("preview_text") or "")
    filler = "&#847;&zwnj;&nbsp;" * 40
    title = _e(email.get("subject") or "")
    return (
        '<!DOCTYPE html>\n<html lang="en" xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">\n<head>\n'
        '<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta http-equiv="X-UA-Compatible" content="IE=edge">\n<meta name="x-apple-disable-message-reformatting">\n'
        '<meta name="format-detection" content="telephone=no, date=no, address=no, email=no, url=no">\n'
        '<meta name="color-scheme" content="light dark">\n<meta name="supported-color-schemes" content="light dark">\n'
        f'<title>{title}</title>\n'
        '<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch>'
        '</o:OfficeDocumentSettings></xml></noscript><![endif]-->\n'
        f'<style>{_HEAD_STYLE}</style>\n</head>\n'
        f'<body class="dm-bg" style="margin:0;padding:0;background-color:{d["bg"]};">\n'
        f'<div style="display:none;font-size:1px;color:{d["bg"]};line-height:1px;max-height:0;max-width:0;opacity:0;'
        f'overflow:hidden;mso-hide:all;">{pre}{filler}</div>\n'
        f'<table role="presentation" class="dm-bg" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'bgcolor="{d["bg"]}" style="background-color:{d["bg"]};"><tr><td align="center" style="padding:24px 0;">\n'
        '<!--[if mso]><table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->\n'
        '<table role="presentation" class="wrap" width="600" cellpadding="0" cellspacing="0" border="0" '
        f'style="width:600px;max-width:600px;margin:0 auto;background-color:{d["card"]};">\n{rows}\n</table>\n'
        '<!--[if mso]></td></tr></table><![endif]-->\n'
        '</td></tr></table>\n</body>\n</html>\n')


def _render_text(email: dict) -> str:
    out: list[str] = []
    for m in email.get("modules") or []:
        t = m.get("type")
        if t == "header":
            out.append(str(m.get("logo_alt") or m.get("brand_name") or "").upper())
        elif t == "hero":
            out += [x for x in (m.get("eyebrow"), m.get("headline"), m.get("subhead")) if x]
            if m.get("cta_label"):
                out.append(f"{m['cta_label']}: {m.get('cta_url') or ''}")
        elif t == "text":
            out += [x for x in (m.get("heading"), m.get("body")) if x]
        elif t == "product_feature":
            out.append(" | ".join(x for x in (m.get("title"), m.get("price")) if x))
            if m.get("line"):
                out.append(m["line"])
            if m.get("cta_url"):
                out.append(f"{m.get('cta_label') or 'View'}: {m['cta_url']}")
        elif t == "product_grid":
            if m.get("heading"):
                out.append(m["heading"])
            for it in m.get("items") or []:
                out.append(f"- {it.get('title')}" + (f" ({it['price']})" if it.get("price") else "") +
                           (f": {it['url']}" if it.get("url") else ""))
        elif t == "proof":
            if m.get("heading"):
                out.append(m["heading"])
            for it in m.get("items") or []:
                out.append(f"\"{it.get('quote')}\" ({it.get('author')})")
        elif t == "offer":
            out += [x for x in (m.get("headline"), (f"Code: {m['code']}" if m.get("code") else ""), m.get("terms")) if x]
        elif t in ("steps", "faq"):
            if m.get("heading"):
                out.append(m["heading"])
            for i, it in enumerate(m.get("items") or [], 1):
                if t == "steps":
                    out.append(f"{i}. " + " ".join(x for x in (it.get("title"), it.get("body")) if x))
                else:
                    out.append(f"{it.get('q')} {it.get('a') or ''}".strip())
        elif t == "founder_note":
            out += [x for x in (m.get("body"), m.get("signature_name"), m.get("signature_role")) if x]
        elif t == "cta":
            if m.get("label"):
                out.append(f"{m['label']}: {m.get('url') or ''}")
        elif t == "footer":
            out += [x for x in (m.get("brand_name"), m.get("store_url"), m.get("reason"), m.get("address")) if x]
            out.append("Unsubscribe: {% unsubscribe_url %}")
        out.append("")
    return brand_brain.strip_em_dashes("\n".join(out).strip() + "\n")


# ------------------------------------------------------------------ copy (angles from the flow and the frameworks)

_ANGLE_BY_FRAMEWORK = {
    "welcome_offer": "intro", "brand_story": "story", "proof_stack": "proof", "objection_faq": "objection",
    "gentle_reminder": "reminder", "incentive_reminder": "reminder", "last_chance": "last_chance",
    "browse_reminder": "browse", "order_expectations": "thanks", "usage_education": "education",
    "single_cross_sell": "cross_sell", "review_ask": "feedback", "vip_access": "vip",
    "replenish_reminder": "replenish", "winback_checkin": "winback", "sunset_confirm": "sunset",
    "founder_note": "founder", "pas": "problem", "bab": "story", "microtopic": "education",
}
_ANGLE_BY_FLOW = {
    "welcome": "intro", "abandoned_checkout": "reminder", "abandoned_cart": "reminder", "browse_abandon": "browse",
    "post_purchase_education": "thanks", "review_request": "feedback", "replenishment": "replenish",
    "winback": "winback", "vip": "vip", "sunset": "sunset",
}


def _short(title: str, max_chars: int = 30) -> str:
    t = re.split(r"\s[-|:]\s|\s\(|,\s", str(title or ""))[0].strip()
    t = re.sub(r"^(?:the|a|an)\s+", "", t, flags=re.I) if len(t) > max_chars else t
    if len(t) <= max_chars:
        return t
    words, out = t.split(), ""
    for w in words:
        if len(f"{out} {w}".strip()) > max_chars:
            break
        out = f"{out} {w}".strip()
    return out or t[:max_chars]


def _facts(kit: dict, product: dict | None, payload: dict, stage_info: dict | None = None) -> dict:
    brand = kit.get("name") or "us"
    p = product or {}
    title = p.get("title") or ""
    short = _short(title) if title else ""
    benefit = p.get("benefit") or next((u for u in kit.get("usps") or []), "") or kit.get("story") or ""
    return {
        "brand": brand,
        "title": title,
        "short": short,
        "noun": f"the {short}" if short and not short.lower().startswith("the ") else (short or "your order"),
        "benefit": _sentence(benefit) if benefit else "",
        "what": p.get("what_it_is") or "",
        "features": p.get("features") or [],
        "url": p.get("url") or kit.get("store_url") or "",
        "store": kit.get("store_url") or "",
        "story": kit.get("story") or "",
        "phrase": _headline_phrase(kit),
        "usps": kit.get("usps") or [],
        "objections": kit.get("objections") or [],
        "pain": next(iter(kit.get("pain_points") or []), ""),
        "occasion": _clean(payload.get("occasion") or ""),
        "goal": _clean(payload.get("goal") or ""),
        "replen_days": (stage_info or {}).get("replenishment_days"),
        "replen_from_data": (stage_info or {}).get("replenishment_source") == "orders",
        "greet": "Hi {{ first_name|default:'there' }},",
    }


def _angle_copy(angle: str, f: dict) -> dict:
    B, noun, short = f["brand"], f["noun"], f["short"] or f["brand"]
    ben = f["benefit"]
    c: dict = {"eyebrow": "", "headline": "", "subhead": "", "body": [], "cta": "Shop now", "subject": "",
               "preview": "", "sms": "", "push_title": "", "push_body": ""}
    if angle == "intro":
        c.update(eyebrow=f"Welcome to {B}", headline=f["phrase"] or (ben or "Glad you are here"),
                 subhead=f["story"] or ben,
                 body=[f"{f['greet']} thanks for signing up.",
                       f"A good place to start is {noun}. {ben}".strip() if f["short"] else ben],
                 cta=f"Shop {short}" if len(short) <= 18 else f"Shop {B}",
                 subject=f"Welcome to {B}", preview=ben or f"Thanks for joining {B}. Here is where to start.",
                 sms=f"thanks for joining. Start with {noun} here:",
                 push_title=f"Welcome to {B}", push_body=ben or f"Thanks for joining. Start with {noun}.")
    elif angle == "story":
        c.update(eyebrow="Our story", headline=f["phrase"] or f"What {B} stands for",
                 subhead=f["story"] or ben,
                 body=[f["story"] or ben, f"That is the idea behind {noun}. {ben}".strip() if f["short"] else ""],
                 cta=f"See {noun}" if len(noun) <= 22 else f"Visit {B}",
                 subject=f"Where {B} began", preview=f["story"] or ben,
                 sms="here is our story, and what we make:", push_title=f"Where {B} began",
                 push_body=f["story"] or ben)
    elif angle == "proof":
        c.update(eyebrow="From our customers", headline=f"What customers say about {short}",
                 subhead=ben, body=[f"Real words from people who bought {noun}, kept as they wrote them."],
                 cta=f"Shop {short}" if len(short) <= 18 else "Shop now",
                 subject=f"What customers say about {short}", preview=f"Real reviews of {noun}, word for word. {ben}",
                 sms=f"see what customers say about {noun}:", push_title=f"Reviews of {short}",
                 push_body=f"Real words from customers who bought {noun}.")
    elif angle == "objection":
        o = (f["objections"] or [{}])[0]
        c.update(eyebrow="Your questions, answered", headline=o.get("q") or f"Questions about {short}?",
                 subhead=o.get("a") or ben, body=[f"Here are straight answers to the questions people ask before they buy {noun}."],
                 cta="Finish your order" if f.get("flow_key") in ("abandoned_checkout", "abandoned_cart") else f"See {short}"[:24],
                 subject=f"Questions about {short}? Answers inside", preview=f"Straight answers before you decide on {noun}.",
                 sms=f"answers to the top questions about {noun}:", push_title=f"Questions about {short}?",
                 push_body="Straight answers before you decide.")
    elif angle in ("reminder", "last_chance"):
        c.update(eyebrow="Saved for you", headline=f"Your {short} is still waiting",
                 subhead=ben, body=[f"{f['greet']} you left {noun} in your cart.",
                                    f"{ben} Your cart is saved, so you can pick up where you stopped.".strip()],
                 cta="Finish your order", subject=f"You left {noun} in your cart" if len(noun) <= 30 else "You left something in your cart",
                 preview=f"Your cart is saved. {ben}".strip(), sms=f"your {short} is still in your cart. Finish your order here:",
                 push_title=f"Still in your cart: {short}", push_body=f"Your cart is saved. {ben}".strip())
    elif angle == "browse":
        c.update(eyebrow="Still deciding?", headline=f"Take another look at {short}",
                 subhead=ben, body=[f"You were looking at {noun}. Here it is again, with a few related picks."],
                 cta=f"See {short}"[:30], subject=f"Still thinking about {noun}?" if len(noun) <= 32 else "Still thinking it over?",
                 preview=f"Here is {noun} again. {ben}".strip(), sms=f"still thinking about {noun}? Take another look:",
                 push_title=f"Still thinking about {short}?", push_body=ben or f"Take another look at {noun}.")
    elif angle == "thanks":
        c.update(eyebrow="Order confirmed", headline=f"Thank you for choosing {B}",
                 subhead=ben, body=[f"{f['greet']} thank you for your order.",
                                    f"You picked {noun}. {ben}".strip() if f["short"] else ben,
                                    "We will email you when it ships, and the next email shows how to get the most from it."],
                 cta="View your product", subject=f"Thank you for your {B} order",
                 preview=f"What happens next with your order, and how to get the most from {noun}.",
                 sms="thank you for your order. We will text you when it ships.", push_title="Thank you for your order",
                 push_body=f"We will let you know when {noun} ships.")
    elif angle == "education":
        c.update(eyebrow="Getting started", headline=f"Get the most from {short}",
                 subhead=f["what"] or ben, body=[f["what"] or ben, "Reply to this email if you have a question. A real person reads every reply."],
                 cta=f"See {short}"[:30], subject=f"Get the most from {noun}",
                 preview=f"A few simple steps to get the result you bought {noun} for.",
                 sms=f"a few quick tips for {noun}:", push_title=f"Tips for {short}",
                 push_body=f"A few simple steps to get the most from {noun}.")
    elif angle == "cross_sell":
        c.update(eyebrow="Pairs well", headline=f"A good match for {short}",
                 subhead=ben, body=[f"{f['greet']} we hope {noun} is working well for you.",
                                    "Here is one product that goes well with it."],
                 cta="Take a look", subject=f"A good match for {noun}"[:60],
                 preview=f"One product that goes well with {noun}, and why.", sms=f"one product that pairs well with {noun}:",
                 push_title=f"Pairs well with {short}", push_body="One product that goes well with your last order.")
    elif angle == "feedback":
        c.update(eyebrow="Your opinion counts", headline=f"How is {short} working for you?",
                 subhead="Your honest review helps the next customer decide, and it tells us what to fix.",
                 body=[f"{f['greet']} you have had {noun} for a little while now.",
                       "Your honest review helps the next customer decide, and it tells us what to fix."],
                 cta="Write a review", subject=f"How is {noun} working for you?" if len(noun) <= 26 else "How is your order working for you?",
                 preview="Tell us what you think. Your review helps the next customer decide.",
                 sms=f"how is {noun} working for you? Leave a review here:", push_title="How is your order?",
                 push_body=f"Tell us what you think of {noun}.")
    elif angle == "replenish":
        days = f.get("replen_days")
        when = (f"It has been about {days} days since your order, which is when customers tend to reorder, "
                "going by past orders." if days and f.get("replen_from_data") else "")
        c.update(eyebrow="Time to restock", headline=f"Running low on {short}?",
                 subhead=ben, body=[f"{f['greet']} you may be close to the end of {noun}.", when or ben],
                 cta="Reorder now", subject=f"Time to restock {noun}?" if len(noun) <= 30 else "Time to restock?",
                 preview=f"Reorder {noun} in a few taps. {ben}".strip(), sms=f"running low on {noun}? Reorder here:",
                 push_title=f"Running low on {short}?", push_body=f"Reorder {noun} in a few taps.")
    elif angle == "winback":
        c.update(eyebrow="It has been a while", headline=f"See what is new at {B}",
                 subhead=ben, body=[f"{f['greet']} it has been a while since your last order, so here is a quick catch up.",
                                    f"Customers keep coming back for {noun}. {ben}".strip() if f["short"] else ben],
                 cta=f"Shop {B}", subject=f"It has been a while. Here is what is new at {B}"[:60],
                 preview=f"A quick catch up from {B}, with what customers buy most.",
                 sms="it has been a while. See what is new:", push_title=f"New at {B}",
                 push_body="See what is new since your last order.")
    elif angle == "vip":
        c.update(eyebrow="Thank you", headline="You are one of our best customers",
                 subhead=f"Thank you for coming back to {B} again and again.",
                 body=[f"{f['greet']} you have ordered from {B} more than most, and we noticed.",
                       "As a thank you, you get first look at what is coming next."],
                 cta="Take a first look", subject=f"A thank you from {B}",
                 preview="You are one of our best customers. Here is a first look at what is next.",
                 sms="thank you for being one of our best customers. Your first look:", push_title=f"A thank you from {B}",
                 push_body="You are one of our best customers. Here is a first look.")
    elif angle == "sunset":
        c.update(eyebrow="Quick check", headline="Do you still want our emails?",
                 subhead=f"You have not opened an email from {B} in a while.",
                 body=[f"{f['greet']} you have not opened our emails in a while, and we do not want to fill your inbox.",
                       "If you want to stay, tap the button below. If you do nothing, we will stop emailing you soon."],
                 cta="Keep me subscribed", subject=f"Do you still want emails from {B}?",
                 preview="One tap keeps you on the list. Otherwise we will stop emailing you soon.",
                 sms="do you still want texts from us? Reply STOP to opt out.", push_title="Still want updates?",
                 push_body=f"Tap to keep getting updates from {B}.")
    elif angle == "founder":
        c.update(eyebrow="A note from us", headline=f"A note from the {B} team",
                 subhead=f["story"] or ben, body=[f"{f['greet']}", f["story"] or ben,
                                                   "Thank you for being part of this. Reply any time; we read every email."],
                 cta=f"Visit {B}", subject=f"A note from the {B} team"[:60],
                 preview=f"What we do, who we do it for, and a thank you. {f['story'] or ''}".strip(),
                 sms="a short note from our team:", push_title=f"A note from {B}",
                 push_body=(f["story"] or ben))
    elif angle == "problem":
        pain = f["pain"]
        c.update(eyebrow=f"Made by {B}", headline=f["phrase"] or (ben or short),
                 subhead=pain or ben, body=[pain, f"{noun[:1].upper()}{noun[1:]} was made for this. {ben}".strip()],
                 cta=f"See {short}"[:30], subject=f"Meet {short}",
                 preview=ben or f"How {noun} helps.", sms=f"meet {noun}:", push_title=f"Meet {short}",
                 push_body=ben)
    else:   # campaign default: product spotlight
        c.update(eyebrow=f["occasion"] or f"From {B}", headline=f["phrase"] or (ben or f"Meet {short}"),
                 subhead=ben if f["phrase"] else (f["what"] or ""),
                 body=[f["goal"] and _sentence(f["goal"]) or "", f"{noun[:1].upper()}{noun[1:]}: {_lower_first(ben)}" if ben and f["short"] else ben],
                 cta=f"Shop {short}" if len(short) <= 18 else "Shop now",
                 subject=(f"{f['occasion']} at {B}" if f["occasion"] else (f"Meet {short}" if f["short"] else f"New from {B}")),
                 preview=ben or f"A closer look at {noun}.", sms=f"take a look at {noun}:",
                 push_title=(f["occasion"] or f"Meet {short}"), push_body=ben or f"A closer look at {noun}.")
    c["body"] = [x for x in c["body"] if x and x.strip()]
    return c


def _clip(text: str, n: int) -> str:
    """Cut at a word boundary so a limit never leaves half a word."""
    s = _clean(text)
    if len(s) <= n:
        return s
    cut = s[: n + 1]
    cut = cut[: cut.rfind(" ")] if " " in cut else s[:n]
    return cut.rstrip(",;:- ")


def _fit_preview(text: str, f: dict) -> str:
    s = _clean(text)
    if len(s) < PREVIEW_MIN:
        extra = f" A short note from {f['brand']}." if f.get("brand") else " Open to read more."
        s = (s + extra).strip()
    if len(s) < PREVIEW_MIN:
        s = (s + " Open it for the details.").strip()
    if len(s) > PREVIEW_MAX:
        cut = s[:PREVIEW_MAX - 1]
        cut = cut[:cut.rfind(" ")] if " " in cut else cut
        s = cut.rstrip(",;: ") + "."
    return s


def _fit_subject(text: str, fallback: str) -> str:
    s = _clean(text)
    if len(s) > SUBJECT_WARN:
        s = _clean(fallback) if fallback and len(_clean(fallback)) <= SUBJECT_WARN else _clip(s, SUBJECT_WARN)
    return s


# ------------------------------------------------------------------ email build

def _pick_recipe(recipes: dict, key: str | None, flow_key: str | None, purpose: str) -> dict:
    if key:
        if key not in recipes:
            raise ValueError(f"Unknown email recipe '{key}'. Pick one of: {', '.join(sorted(recipes))}.")
        return recipes[key]
    want = flow_key if purpose == "flow" and flow_key else "campaign"
    for r in recipes.values():
        if want in (r.get("best_for") or []):
            return r
    if not recipes:
        raise RetentionKnowledgeMissing("knowledge/retention/email_recipes.json has no recipes.")
    return next(iter(recipes.values()))


def _pick_framework(frameworks: dict, key: str | None, flow_key: str | None, purpose: str, kind: str) -> dict | None:
    if key:
        if key not in frameworks:
            raise ValueError(f"Unknown copy framework '{key}'. Pick one of: {', '.join(sorted(frameworks))}.")
        return frameworks[key]
    want = flow_key if purpose == "flow" and flow_key else "campaign"
    for fw in frameworks.values():
        if fw.get("kind") == kind and want in (fw.get("best_for") or []):
            return fw
    return None


def _resolve_offer(kit: dict, raw) -> dict | None:
    if raw in (None, "", False):
        return None
    if isinstance(raw, dict):
        txt = _clean(raw.get("text") or raw.get("headline") or "")
        if not txt:
            return None
        return {"text": txt, "code": _clean(raw.get("code") or ""), "terms": _clean(raw.get("terms") or ""),
                "ends_at": _clean(raw.get("ends_at") or ""), "source": "owner input"}
    s = _clean(raw)
    for o in kit.get("offers") or []:
        if s in (o.get("id"), o.get("text")):
            return {"text": o["text"], "code": "", "terms": "", "ends_at": "", "source": o["source"]}
    return {"text": s, "code": "", "terms": "", "ends_at": "", "source": "owner input"}


def _product_card(p: dict, store_url: str = "") -> dict:
    img = dict(p.get("image") or {}) or None
    if img:
        img["alt"] = p.get("title") or img.get("alt") or ""
    return {"product_id": p["id"], "title": p.get("title") or "", "price": p.get("price") or "",
            "url": p.get("url") or store_url, "image": img}


def _framework_body(fw: dict | None, f: dict, kit: dict, base: list[str]) -> list[str]:
    """Map a full_email framework's structure to sentences built only from brand facts."""
    if not fw or fw.get("kind") != "full_email":
        return base
    out: list[str] = []
    for step in fw.get("structure") or []:
        s = str(step).lower()
        line = ""
        if re.search(r"problem|pain|worr", s) and f.get("pain"):
            line = f["pain"]
        elif re.search(r"origin|founder saw|why the founder|story", s) and f.get("story"):
            line = f["story"]
        elif re.search(r"differen|concrete detail|mechanism", s) and f.get("usps"):
            line = f["usps"][0]
        elif re.search(r"special|reason it was a good", s) and f.get("benefit"):
            line = f["benefit"]
        if line and line not in out and line not in base:
            out.append(line)
    merged = list(base)
    for line in out:
        if line not in merged:
            merged.append(line)
    return merged[:4]


def _modules_for(arc: list[str], kit: dict, copy: dict, f: dict, products: list[dict], offer: dict | None,
                 notes: list[str], flow_key: str | None, angle: str) -> list[dict]:
    mods: list[dict] = []
    hero_p = products[0] if products else None
    logo = kit.get("logo") or {}
    arc = [a for a in arc if a in MODULE_TYPES]
    if not arc or arc[0] != "header" and "founder_note" not in arc[:1]:
        arc = ["header", *[a for a in arc if a != "header"]]
    if "footer" not in arc:
        arc.append("footer")
    else:
        arc = [a for a in arc if a != "footer"] + ["footer"]
    used_text = 0
    for t in arc:
        if t == "header":
            mods.append({"type": "header", "logo_url": _img_src(logo) if logo.get("format") != "svg" else "",
                         "logo_alt": kit.get("name") or "", "logo": logo if logo.get("format") != "svg" else {},
                         "brand_name": kit.get("name") or "", "link": kit.get("store_url") or "", "nav_links": []})
        elif t == "hero":
            img = dict((hero_p or {}).get("image") or {}) or None
            if img:
                img["alt"] = (hero_p or {}).get("title") or ""
            mods.append({"type": "hero", "eyebrow": copy["eyebrow"], "headline": copy["headline"],
                         "subhead": copy["subhead"], "image": img, "image_url": _img_src(img),
                         "image_alt": (img or {}).get("alt", ""), "cta_label": copy["cta"],
                         "cta_url": f["url"], "construction": "image then text block"})
        elif t == "text":
            body = copy["body"] if used_text == 0 else ([f["story"]] if f.get("story") else copy["body"][1:])
            used_text += 1
            if body:
                mods.append({"type": "text", "heading": "", "body": "\n\n".join(body)})
        elif t == "product_feature":
            p = products[1] if (len(products) > 1 and angle == "cross_sell") else hero_p
            if p:
                card = _product_card(p, kit.get("store_url") or "")
                mods.append({"type": "product_feature", "product_id": p["id"], "title": card["title"],
                             "image": card["image"], "image_url": _img_src(card["image"]),
                             "image_alt": card["title"], "line": p.get("benefit") or "", "price": card["price"],
                             "price_source": (p.get("sources") or {}).get("price", ""),
                             "cta_label": "View product", "cta_url": card["url"]})
        elif t == "product_grid":
            shown = 1 if ("product_feature" in arc or not products) else 0   # the featured product is not repeated
            store = kit.get("store_url") or ""
            items = [_product_card(p, store) for p in products[shown:shown + 3]] or \
                [_product_card(p, store) for p in products[:3]]
            if len(items) >= 2:
                mods.append({"type": "product_grid", "heading": "Customers also look at" if angle != "winback" else "Most loved",
                             "product_ids": [x["product_id"] for x in items], "columns": 3 if len(items) >= 3 else 2,
                             "items": items})
        elif t == "proof":
            quotes = list(kit.get("proof") or [])
            clean_quotes = [q for q in quotes if brand_grounding.lint_copy_quality(q["quote"], None).get("passed")]
            pick = (clean_quotes or quotes)[:3]
            if pick:
                mods.append({"type": "proof", "heading": "What customers say",
                             "items": [{"quote": q["quote"], "author": q["author"], "source": q["source"]} for q in pick],
                             "source": pick[0]["source"]})
            elif "No customer reviews" not in " ".join(notes):
                notes.append("No customer reviews are in the Brand Brain yet, so this email has no proof block. "
                             "Add real reviews to customer-avatars.md (Grounded In) to use one.")
        elif t == "offer":
            if offer:
                mods.append({"type": "offer", "eyebrow": "Your offer", "headline": offer["text"], "code": offer.get("code") or "",
                             "terms": offer.get("terms") or "", "ends_at": offer.get("ends_at") or "",
                             "source": offer["source"]})
            elif "no offer" not in " ".join(notes).lower():
                notes.append("This recipe has an offer block, but no offer was given and none is in the Brand Brain, "
                             "so the email has no offer. Add one in the brief to include it.")
        elif t == "steps":
            items = [{"title": _sentence(x).rstrip("."), "body": ""} for x in f.get("features") or []][:4]
            if len(items) < 2:
                items = [{"title": _sentence(u).rstrip("."), "body": ""} for u in f.get("usps") or []][:3]
            if len(items) >= 2:
                head = "What you get" if angle in ("thanks", "intro") else "Get the most from it"
                mods.append({"type": "steps", "heading": head, "items": items,
                             "source": "brand_brain/products-and-positioning.md (Key features)"
                             if f.get("features") else "brand_brain/brand-guidelines.md (USPs)"})
        elif t == "faq":
            items = [{"q": o["q"], "a": o["a"]} for o in (kit.get("objections") or [])][:4]
            if items:
                mods.append({"type": "faq", "heading": "Questions people ask", "items": items,
                             "source": "brand_brain/customer-avatars.md (What Almost Stops Them)"})
            else:
                notes.append("No objection answers are in the Brand Brain yet, so the questions block was left out.")
        elif t == "founder_note":
            body = "\n\n".join(x for x in (f["greet"], f.get("story") or f.get("benefit"),
                                           "Thank you for being here. Reply any time; a real person reads every email.") if x)
            mods.append({"type": "founder_note", "body": body, "signature_name": f"The {kit.get('name') or ''} team".strip(),
                         "signature_role": "", "photo_url": ""})
        elif t == "cta":
            prev = mods[-1] if mods else {}
            if prev.get("type") in ("hero", "cta") and (prev.get("cta_label") or prev.get("label")) == copy["cta"]:
                continue   # the same button right above already does this job (e.g. when no offer sits between)
            mods.append({"type": "cta", "label": copy["cta"], "url": f["url"], "style": "primary", "note": ""})
        elif t == "divider":
            mods.append({"type": "divider", "style": "line", "height": 1})
        elif t == "footer":
            addr = kit.get("address") or "{{ organization.full_address }}"
            mods.append({"type": "footer", "brand_name": kit.get("name") or "", "store_url": kit.get("store_url") or "",
                         "category_links": [], "social_links": [],
                         "reason": f"You are getting this email because you signed up with {kit.get('name') or 'us'}.",
                         "address": addr, "address_source": (kit.get("sources") or {}).get("address") or
                         "Klaviyo account address tag", "unsubscribe_tag": "{% unsubscribe %}",
                         "preferences_link": ""})
    return mods


def _copy_fields(m: dict) -> list[tuple[str, str]]:
    """(field, text) pairs of generated copy in a module. Product titles, prices and quotes are facts, not copy."""
    t = m.get("type")
    keys = {"hero": ("eyebrow", "headline", "subhead", "cta_label"), "text": ("heading", "body"),
            "product_feature": ("line", "cta_label"), "product_grid": ("heading",), "proof": ("heading",),
            "offer": ("eyebrow",), "steps": ("heading",), "faq": ("heading",), "founder_note": ("body",),
            "cta": ("label", "note"), "footer": ("reason",)}.get(t, ())
    return [(k, str(m.get(k) or "")) for k in keys if m.get(k)]


_LABEL_FIELDS = {"eyebrow", "headline", "heading", "cta_label", "label", "subject"}


def _copy_text(email: dict) -> str:
    lines: list[str] = []
    if email.get("subject"):
        lines.append("# " + str(email["subject"]))
    if email.get("preview_text"):
        lines.append(str(email["preview_text"]))
    if email.get("designed_html"):
        # prices, buttons, captions and stat labels have no closing punctuation: they are labels, not sentences
        return "\n".join(lines + [ln if re.search(r"[.!?:]\W*$", ln) else "# " + ln
                                  for ln in _visible_text(email["designed_html"])])
    for m in email.get("modules") or []:
        for k, v in _copy_fields(m):
            for para in str(v).split("\n\n"):
                if para.strip():
                    lines.append(("# " if k in _LABEL_FIELDS else "") + para.strip())
        if m.get("type") == "steps":
            for it in m.get("items") or []:
                if it.get("title"):
                    lines.append("# " + str(it["title"]))
    return "\n".join(lines)


# ------------------------------------------------------------------ AI writing (2 Dec): AI writes, Brand Brain checks

_AI_BLOCKS = {
    "hero": "eyebrow, headline, subhead, cta_label, product_id (which product's photo leads; optional)",
    "text": "heading (optional), body (paragraphs split by a blank line)",
    "product_feature": "product_id, line (one or two sentences), cta_label",
    "product_grid": "heading, product_ids (2 or 3 ids)",
    "proof": "heading, quote_indexes (1 to 3 indexes from REVIEWS; the quotes are shown word for word)",
    "offer": "eyebrow (only when FACTS has an approved_offer; the offer text itself is shown as given)",
    "steps": "heading, items: [{title, body}] (2 to 4)",
    "faq": "heading, items: [{q, a}] (answers must come from FACTS)",
    "founder_note": "body (a short personal note; the sign-off is added for you)",
    "cta": "label",
    "divider": "(no fields)",
}
_AI_TEXT_KEYS = {"hero": ("eyebrow", "headline", "subhead", "cta_label"), "text": ("heading", "body"),
                 "product_feature": ("line", "cta_label"), "product_grid": ("heading",), "proof": ("heading",),
                 "offer": ("eyebrow",), "steps": ("heading",), "faq": ("heading",), "founder_note": ("body",),
                 "cta": ("label",)}
AI_OFF_NOTE = ("AI writing was not reachable ({why}), so this draft is built from Brand Brain facts with a fixed "
               "template. Pick a model for \"Writing emails, pages and ads\" on the Models screen, then build it again.")


def _ai_facts(kit: dict, products: list[dict], offer: dict | None, f: dict) -> dict:
    """The Brand Brain as facts only: what is true, never which words to use."""
    return {
        "brand": kit.get("name") or "", "store_url": kit.get("store_url") or "", "category": kit.get("category") or "",
        "currency": kit.get("currency") or "", "market": kit.get("market") or "",
        "about": kit.get("story") or "", "what_sets_it_apart": kit.get("usps") or [],
        "customer_problems": kit.get("pain_points") or [],
        "products": [{"id": p["id"], "title": p.get("title") or "", "price": p.get("price") or "",
                      "what_it_is": p.get("what_it_is") or "", "benefit": p.get("benefit") or "",
                      "features": p.get("features") or []} for p in products[:8]],
        "reviews": [{"index": i, "quote": q.get("quote") or "", "author": q.get("author") or ""}
                    for i, q in enumerate((kit.get("proof") or [])[:8])],
        "questions_customers_ask": [{"q": o.get("q") or "", "a": o.get("a") or ""} for o in (kit.get("objections") or [])[:6]],
        "approved_offer": ({k: offer.get(k) for k in ("text", "code", "terms", "ends_at") if offer.get(k)} if offer else
                           "none: do not mention any offer, discount, sale or free shipping"),
        "reorder_gap_days_from_orders": f.get("replen_days") if f.get("replen_from_data") else None,
        "occasion": f.get("occasion") or "",
    }


def _ai_voice(kit: dict) -> dict:
    v = kit.get("voice") or {}
    return {"personality": v.get("personality") or "", "sounds_like": v.get("writes_like") or "",
            "do": v.get("do") or [], "never": v.get("dont") or [], "banned_words": kit.get("banned_words") or [],
            "claims_the_brand_never_makes": kit.get("banned_claims") or []}


def _ai_brief_lines(kit: dict, payload: dict, f: dict, chosen: list[dict], arc: list[str], fw: dict | None,
                    purpose: str, flow_key: str | None, step: int | None, verb: str = "Write") -> list[str]:
    what = (f"step {step} of the {flow_key.replace('_', ' ')} flow" if purpose == "flow" and flow_key else "a campaign email")
    brief_lines = [f"{verb} {what} for {kit.get('name') or 'the brand'}."]
    for label, val in (("Goal", f.get("goal") or payload.get("step_goal")), ("Occasion", f.get("occasion")),
                       ("Owner's brief", payload.get("brief")), ("This step's job", payload.get("step_goal")),
                       ("The whole flow", payload.get("flow_context"))):
        if val:
            brief_lines.append(f"{label}: {_clean(val)}")
    if fw:
        brief_lines.append(f"A framework that often works here: {fw.get('name') or fw.get('key')} "
                           f"({_clean(fw.get('when') or fw.get('use') or '')}). A hint, not a rule.")
    if arc:
        brief_lines.append("A common layout for this kind of email: " + ", ".join(a for a in arc if a not in ("header", "footer"))
                           + ". A hint only: choose the layout that works best.")
    if chosen:
        brief_lines.append(f"Lead product unless the brief says otherwise: {chosen[0]['id']}"
                           f" ({chosen[0].get('title') or ''}).")
    return brief_lines


AI_DESIGN_NOTE = ("AI design was not reachable ({why}), so this email uses the block layout instead.")
DESIGNED_EDIT_NOTE = ("This email was designed by AI as one piece. Describe the change you want, or switch it to the "
                      "block editor first.")


def _ai_designed_email(root: Path, kit: dict, payload: dict, f: dict, chosen: list[dict], offer: dict | None,
                       arc: list[str], flow_key: str | None, step: int | None, purpose: str, fw: dict | None, *,
                       writer=None, checker=None, current_html: str = "", instruction: str = "") -> dict:
    """The design model lays out and writes the whole email as HTML; the Brand Brain checks facts, safety and the
    brand's own design rules. {ok, html, subject, preview, notes, warnings, meta} or {ok: False, error}."""
    from core.engine import ai_design
    products = list(chosen or kit.get("products") or [])
    lines = _ai_brief_lines(kit, payload, f, chosen, arc, fw, purpose, flow_key, step, verb="Design and write")
    if current_html:
        lines.append("The owner wants a change to the email under EXISTING PAGE (it is this email as it is now). "
                     f"The change: {_clean(instruction)}. Change what that needs and keep the rest of the design.")
    logo = kit.get("logo") or {}
    logo_src = _img_src(logo) if logo.get("format") != "svg" else ""
    images = ([{"url": logo_src, "what": f"{kit.get('name') or 'brand'} logo"}] if logo_src else []) + [
        {"url": _img_src(p.get("image")), "what": f"{p.get('title') or ''}: product photo"}
        for p in products[:8] if _img_src(p.get("image"))]
    links = [x for x in [kit.get("store_url") or ""] + [p.get("url") or "" for p in products[:8]] if x]
    fonts = {k: v for k, v in (kit.get("fonts") or {}).items() if isinstance(v, str)} \
        if isinstance(kit.get("fonts"), dict) else {}
    colours = {k: v for k, v in (kit.get("colors") or {}).items() if isinstance(v, str)} \
        if isinstance(kit.get("colors"), dict) else {}
    style = ai_design.brand_style(root, palette=colours, fonts=fonts, logo_url=logo_src)
    existing = current_html[:40000] if current_html else \
        ai_design.existing_page(root, kit.get("store_url") or "")["digest"]
    schema = ('{"subject": "under 60 characters", "preview_text": "40 to 110 characters that add to the subject", '
              '"html": "the full email document", "design_notes": "one line on the idea and the design"}\n'
              "Klaviyo tags such as {{ first_name|default:'there' }} are allowed in the words and links. Mark the main "
              'button\'s table cell with data-cta="primary". Give every <img> a width attribute and alt text.')
    res = ai_design.design_checked(
        root, medium="email", job="email", brief="\n".join(lines), facts=_ai_facts(kit, products, offer, f),
        voice=_ai_voice(kit), style=style, existing=existing, images=images, links=links, schema=schema,
        offer_ok=bool(offer), banned_words=kit.get("banned_words") or [], banned_claims=kit.get("banned_claims") or [],
        writer=writer, checker=checker)
    if not res["ok"]:
        return {"ok": False, "error": res.get("error") or "no reply"}
    data = res["data"] or {}
    notes = list(res["notes"]) + [f"Taken out for safety: {r}" for r in res["removed"]]
    return {"ok": True, "html": res["html"], "subject": _clean(data.get("subject") or ""),
            "preview": _clean(data.get("preview_text") or ""), "notes": notes, "warnings": res["design_warnings"],
            "meta": {"copy_source": "ai", "design_source": "ai", "model": res.get("model") or "",
                     "idea": _clean(data.get("design_notes") or ""), "checked_by": res.get("checked_by") or [],
                     "issues_found": res.get("issues_found", 0), "issues_fixed": res.get("issues_fixed", 0),
                     "lines_removed": len(res["notes"]), "design_warnings": res["design_warnings"]}}


def _ai_email(root: Path, kit: dict, payload: dict, f: dict, chosen: list[dict], offer: dict | None, arc: list[str],
              base_copy: dict, flow_key: str | None, step: int | None, purpose: str, fw: dict | None, angle: str,
              art_keys: list[str], writer=None, checker=None) -> dict:
    """Ask the copywriting model for the whole email (subject, layout and every line), check it against the Brand Brain,
    and build the modules. {ok, modules, subject, preview, art_direction, notes, meta} or {ok: False, error}."""
    from core.engine import ai_writer
    brief_lines = _ai_brief_lines(kit, payload, f, chosen, arc, fw, purpose, flow_key, step)
    schema = (
        '{"subject": "under 60 characters", "preview_text": "40 to 110 characters that add to the subject", '
        '"art_direction": "one of: ' + ", ".join(art_keys) + '", '
        '"blocks": [{"type": "<block type>", "...": "fields for that type"}], '
        '"why": "one line on the idea behind this email"}\n'
        "Block types and their fields:\n" + "\n".join(f"  {k}: {v}" for k, v in _AI_BLOCKS.items())
        + "\nUse 3 to 8 blocks in the order you think works best. The logo header and the legal footer are added for "
          "you. Use only product ids and review indexes that are in FACTS. Klaviyo tags such as "
          "{{ first_name|default:'there' }} are allowed.")
    res = ai_writer.write_checked(
        root, job="email", brief="\n".join(brief_lines), facts=_ai_facts(kit, chosen or kit.get("products") or [], offer, f),
        voice=_ai_voice(kit), schema=schema, offer_ok=bool(offer), banned_words=kit.get("banned_words") or [],
        banned_claims=kit.get("banned_claims") or [], writer=writer, checker=checker)
    if not res["ok"]:
        return {"ok": False, "error": res.get("error") or "no reply"}
    data = res["data"]
    notes = ai_writer.drop_open(data, res["open_issues"])
    by_id = {p["id"]: p for p in kit.get("products") or []}
    proof = list(kit.get("proof") or [])
    mods: list[dict] = []
    for b in data.get("blocks") or []:
        if not isinstance(b, dict):
            continue
        t = str(b.get("type") or "")
        if t not in MODULE_TYPES or t in ("header", "footer") or (t == "offer" and not offer):
            continue
        want = [str(x) for x in ([b.get("product_id")] if b.get("product_id") else []) + list(b.get("product_ids") or [])]
        want = list(dict.fromkeys(i for i in want if i in by_id))
        prods = [by_id[i] for i in want] + [p for p in chosen if p["id"] not in want] if want else list(chosen)
        sk = [m for m in _modules_for([t], kit, base_copy, f, prods, offer, [], flow_key, angle) if m.get("type") == t]
        if not sk:
            continue
        m = sk[0]
        for k in _AI_TEXT_KEYS.get(t, ()):
            v = b.get(k)
            if isinstance(v, str):
                if v.strip():
                    m[k] = v.strip()
                elif k in ("body", "line", "headline"):
                    m[k] = ""
        if t == "proof":
            idx = [int(i) for i in b.get("quote_indexes") or [] if str(i).isdigit() and int(i) < len(proof)][:3]
            if idx:
                m["items"] = [{"quote": proof[i]["quote"], "author": proof[i]["author"], "source": proof[i]["source"]}
                              for i in idx]
        if t == "steps":
            items = [{"title": _clean(it.get("title") or ""), "body": _clean(it.get("body") or "")}
                     for it in b.get("items") or [] if isinstance(it, dict) and _clean(it.get("title") or "")][:4]
            if len(items) >= 2:
                m["items"], m["source"] = items, "written by AI, checked against the Brand Brain"
        if t == "faq":
            items = [{"q": _clean(it.get("q") or ""), "a": _clean(it.get("a") or "")}
                     for it in b.get("items") or [] if isinstance(it, dict) and _clean(it.get("q") or "")
                     and _clean(it.get("a") or "")][:4]
            if items:
                m["items"] = items
        if t in ("text", "founder_note") and not str(m.get("body") or "").strip():
            continue
        if t == "hero" and not str(m.get("headline") or "").strip():
            m["headline"] = base_copy.get("headline") or ""
        if t == "hero" and want and by_id[want[0]].get("url"):
            m["cta_url"] = by_id[want[0]]["url"]
        if t == "cta" and mods and mods[-1].get("type") in ("hero", "cta") and \
                (mods[-1].get("cta_label") or mods[-1].get("label")) == m.get("label"):
            continue
        mods.append(m)
    if len(mods) < 2:
        return {"ok": False, "error": "the AI draft had fewer than two usable blocks"}
    frame = _modules_for([], kit, base_copy, f, chosen, offer, [], flow_key, angle)
    modules = [frame[0], *mods, frame[-1]]
    art = str(data.get("art_direction") or "")
    return {"ok": True, "modules": modules, "subject": _clean(data.get("subject") or ""),
            "preview": _clean(data.get("preview_text") or ""), "art_direction": art if art in art_keys else "",
            "notes": notes,
            "meta": {"copy_source": "ai", "model": res.get("model") or "", "idea": _clean(data.get("why") or ""),
                     "checked_by": res.get("checked_by") or [], "issues_found": res.get("issues_found", 0),
                     "issues_fixed": res.get("issues_fixed", 0), "lines_removed": len(notes)}}


def _build_email(root: Path, kit: dict, grounding: dict, payload: dict, by: str,
                 stage_info: dict | None = None, *, writer=None, checker=None) -> dict:
    payload = dict(payload or {})
    purpose = str(payload.get("purpose") or "campaign").strip().lower()
    if purpose not in ("campaign", "flow"):
        raise ValueError("purpose must be campaign or flow")
    flow_key = str(payload.get("flow_key") or "").strip() or None
    if purpose == "flow" and flow_key not in FLOW_KEYS:
        raise ValueError(f"Unknown flow '{flow_key}'. Pick one of: {', '.join(FLOW_KEYS)}.")
    step = payload.get("step")
    step = int(step) if isinstance(step, (int, float, str)) and str(step).strip().lstrip("-").isdigit() else None

    R = _recipes()
    frameworks = _frameworks()
    notes: list[str] = []
    if purpose == "flow":
        bp_steps = ((_blueprints()["flows"].get(flow_key) or {}).get("steps") or [])
        email_steps = [(i, s) for i, s in enumerate(bp_steps, 1) if (s.get("channel") or "email") == "email"]
        st = next((s for i, s in email_steps if i == step), None) or (email_steps[0][1] if email_steps and not step else None)
        if st:
            if not payload.get("framework") and st.get("framework") in frameworks:
                payload["framework"] = st["framework"]
            if not payload.get("recipe") and st.get("recipe") in R["recipes"]:
                payload["recipe"] = st["recipe"]
        if payload.get("framework") in ("last_chance", "incentive_reminder") and not payload.get("offer"):
            payload["framework"] = "winback_checkin" if flow_key == "winback" else "gentle_reminder"
            if payload.get("recipe") in ("last_call", "promo_hero"):
                first = email_steps[0][1].get("recipe") if email_steps else None
                payload["recipe"] = first if first in R["recipes"] and first != "last_call" else None
            notes.append("This step reminds people of an offer, and no offer was approved, so it is a plain "
                         "reminder instead.")
    recipe = _pick_recipe(R["recipes"], payload.get("recipe"), flow_key, purpose)
    fw = _pick_framework(frameworks, payload.get("framework"), flow_key, purpose, "full_email")
    subj_fw = _pick_framework(frameworks, None, flow_key, purpose, "subject")
    cta_fw = _pick_framework(frameworks, None, flow_key, purpose, "cta")
    art_key = str(payload.get("art_direction") or "").strip()
    if art_key and R["art"] and art_key not in R["art"]:
        raise ValueError(f"Unknown art direction '{art_key}'. Pick one of: {', '.join(sorted(R['art']))}.")
    if not art_key:
        art_key = "warm_founder" if recipe.get("key") in ("plain_note",) else (
            "bold_color_block" if recipe.get("tier") == "hero" else next(iter(R["art"]), ""))

    products_all = kit.get("products") or []
    by_id = {p["id"]: p for p in products_all}
    ids = [str(x) for x in payload.get("product_ids") or [] if str(x).strip()]
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise ValueError(f"Unknown product id: {', '.join(unknown)}. Use the ids from the brand kit.")
    chosen = [by_id[i] for i in ids]
    if not chosen:
        hero = by_id.get(kit.get("hero_product_id") or "")
        chosen = ([hero] if hero else []) + [p for p in products_all if p is not hero]
    else:
        chosen = chosen + [p for p in products_all if p not in chosen]
    chosen = [p for p in chosen if p][:5]

    offer = _resolve_offer(kit, payload.get("offer"))
    arc = list(recipe.get("arc") or [])
    if not offer and "offer" in arc and _auto_offers(kit):
        # Never guess which Brand Brain line is a live offer: the owner picks one in the brief.
        notes.append("No offer added. Brand Brain lists offers; pick one under Offer if this email should carry it.")
    f = _facts(kit, chosen[0] if chosen else None, payload, stage_info)
    f["flow_key"] = flow_key
    angle = _ANGLE_BY_FRAMEWORK.get((fw or {}).get("key") or "", "") or (
        _ANGLE_BY_FLOW.get(flow_key or "", "") if purpose == "flow" else "")
    if purpose == "campaign" and not payload.get("framework"):
        angle = ""
    if angle == "proof" and not kit.get("proof"):
        angle = _ANGLE_BY_FLOW.get(flow_key or "", "") if purpose == "flow" else ""
        notes.append("No customer reviews are in the Brand Brain, so this email leads with the product instead of "
                     "reviews.")
    copy = _angle_copy(angle, f)
    copy["body"] = _framework_body(fw, {**f, "pain": f.get("pain")}, kit, copy["body"])
    if offer and angle in ("reminder", "last_chance", "winback", ""):
        copy["subhead"] = copy["subhead"] or offer["text"]
    if not chosen:
        notes.append("No products were found in the Brand Brain or store data, so the email has no product blocks.")

    modules = _modules_for(arc, kit, copy, f, chosen, offer, notes, flow_key, angle)
    ai_meta: dict = {"copy_source": "template"}
    designed_html = ""
    design_fail = ""
    if str(payload.get("build") or "design").strip().lower() != "blocks":
        dz = _ai_designed_email(root, kit, payload, f, chosen, offer, arc, flow_key, step, purpose, fw,
                                writer=writer, checker=checker)
        if dz.get("ok"):
            designed_html = dz["html"]
            frame = _modules_for([], kit, copy, f, chosen, offer, [], flow_key, angle)
            modules = [m for m in frame if m.get("type") == "footer"]
            copy["subject"] = dz["subject"] or copy["subject"]
            copy["preview"] = dz["preview"] or copy["preview"]
            notes = [n for n in notes if "offer block" not in n and "proof block" not in n
                     and "questions block" not in n] + dz["notes"]
            ai_meta = dz["meta"]
        else:
            design_fail = dz.get("error") or "no reply"
    ai = {"ok": False, "error": design_fail} if designed_html else _ai_email(
        root, kit, payload, f, chosen, offer, arc, copy, flow_key, step, purpose, fw, angle,
        sorted(R["art"]) or ["default"], writer=writer, checker=checker)
    if designed_html:
        pass
    elif ai.get("ok"):
        if design_fail:
            notes.append(AI_DESIGN_NOTE.format(why=design_fail))
        modules = ai["modules"]
        copy["subject"] = ai["subject"] or copy["subject"]
        copy["preview"] = ai["preview"] or copy["preview"]
        if ai["art_direction"] and not payload.get("art_direction"):
            art_key = ai["art_direction"]
        notes = [n for n in notes if "proof block" not in n and "questions block" not in n] + ai["notes"]
        ai_meta = ai["meta"]
    else:
        ai_meta["why_template"] = ai.get("error") or ""
        notes.append(AI_OFF_NOTE.format(why=ai.get("error") or "no reply"))
    # Run every generated line through the slop cleaner
    for m in modules:
        for k, v in _copy_fields(m):
            if k == "body" and m.get("type") in ("text", "founder_note"):
                m[k] = "\n\n".join(_polish(p, grounding) for p in v.split("\n\n") if p.strip())
            else:
                m[k] = _polish(v, grounding)
        if m.get("type") == "steps":
            for it in m.get("items") or []:
                it["title"] = _polish(it.get("title") or "", grounding)
    fallback = f"Meet {f['short']}" if f.get("short") and len(f["short"]) <= 40 else f"From {kit.get('name') or 'us'}"
    subject = _polish(_fit_subject(copy["subject"], fallback), grounding)
    preview = _polish(_fit_preview(copy["preview"], f), grounding)
    preview = _fit_preview(preview, f)

    design = _design(kit, art_key)
    now = _now_iso()
    name_bits = [kit.get("name") or "", (flow_key or "campaign").replace("_", " "),
                 f"step {step}" if step else (f["occasion"] or f["goal"][:40] if (f["occasion"] or f["goal"]) else "")]
    email = {
        "id": _new_id("em"), "kind": "email", "name": " ".join(x for x in name_bits if x).strip(),
        "purpose": purpose, "flow_key": flow_key, "step": step, "goal": f["goal"], "occasion": f["occasion"],
        "subject": subject, "preview_text": preview,
        "framework": (fw or {}).get("key") or (payload.get("framework") or ""),
        "copy_plan": {"subject_framework": (subj_fw or {}).get("key"), "cta_framework": (cta_fw or {}).get("key"),
                      "angle": angle or "spotlight"},
        "recipe": recipe.get("key"), "art_direction": art_key, "modules": modules, "design": design,
        "html": "", "text_version": "", "lint": {},
        "grounding": {
            "brand_name": kit.get("name") or "",
            "sources": {k: v for k, v in (kit.get("sources") or {}).items() if v},
            "product_ids": [p["id"] for p in chosen],
            "products": [_product_card(p) for p in chosen],
            "proof": [{"quote": q["quote"], "author": q["author"], "source": q["source"]} for q in kit.get("proof") or []],
            "offers": [{"text": o["text"], "source": o["source"]} for o in kit.get("offers") or []],
            "offer_used": offer,
            "banned_words": kit.get("banned_words") or [],
            "banned_claims": kit.get("banned_claims") or [],
        },
        "cards": [],
        "notes": notes,
        "copy_source": ai_meta.get("copy_source", "template"), "written_by": ai_meta,
        "design_source": "ai" if designed_html else "blocks", "designed_html": designed_html,
        "build_payload": {k: v for k, v in payload.items() if k != "build"},
        "created_at": now, "updated_at": now, "by": str(by or "owner"),
    }
    return email


def _designed_footer(email: dict) -> str:
    d = email.get("design") or _design({})
    rows = "".join(_module_html(m, d, email) for m in email.get("modules") or []
                   if isinstance(m, dict) and m.get("type") == "footer")
    return ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td align="center">'
            '<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:600px;max-width:600px;margin:0 auto;">{rows}</table></td></tr></table>')


def _visible_text(html_doc: str) -> list[str]:
    body = re.sub(r"(?is)<(style|head|script)[^>]*>.*?</\1>", " ", str(html_doc or ""))
    body = re.sub(r"(?is)<div[^>]*display:none[^>]*>.*?</div>", " ", body)
    body = re.sub(r"(?i)<br\s*/?>|</(p|h[1-6]|li|tr|div|td|blockquote)>", "\n", body)
    text = _html.unescape(re.sub(r"<[^>]+>", " ", body))
    return [ln for ln in (" ".join(x.split()) for x in text.split("\n")) if ln]


def _finish_email(root: Path, email: dict, grounding: dict | None, *, cards: bool = True) -> dict:
    if email.get("designed_html"):
        from core.engine import ai_design
        doc = ai_design.finish_email(email["designed_html"], footer_html=_designed_footer(email),
                                     preview_text=email.get("preview_text") or "")
        if "color-scheme" not in doc:
            meta = ('<meta name="color-scheme" content="light dark">'
                    '<meta name="supported-color-schemes" content="light dark">')
            m = re.search(r"(?i)<head[^>]*>", doc)
            doc = doc[:m.end()] + meta + doc[m.end():] if m else doc
        email["html"] = doc
        lines = _visible_text(doc)
        email["text_version"] = "\n\n".join(lines) + "\n\nUnsubscribe: {% unsubscribe_url %}\n"
    else:
        email["html"] = _render_html(email)
        email["text_version"] = _render_text(email)
    email["lint"] = lint_email(email, grounding)
    if cards:
        q = " ".join(x for x in ("email", (email.get("flow_key") or "campaign").replace("_", " "),
                                 email.get("framework") or "", email.get("recipe") or "", "design copy") if x)
        email["cards"] = _cards(root, q, limit=4)
        if email.get("purpose") == "flow" and email.get("flow_key"):
            try:
                bp = _blueprints()["flows"].get(email["flow_key"]) or {}
                email["cards"] = list(dict.fromkeys([*email["cards"], *[str(c) for c in bp.get("cards") or []]]))[:8]
            except RetentionKnowledgeMissing:
                pass
    return _clean_obj(email)


def _save_email(root: Path, email: dict) -> None:
    base = _desk(root) / "emails"
    _write_json(base / f"{email['id']}.json", email)
    _write_text(base / f"{email['id']}.html", email.get("html") or "")


def _load(root: Path, folder: str, item_id: str) -> dict:
    p = _desk(root) / folder / f"{_safe_id(item_id)}.json"
    data = _read_json(p, None)
    if not isinstance(data, dict):
        raise ValueError(f"No saved {folder[:-1]} has the id {item_id}.")
    return data


def generate_email(root: Path, payload: dict, by: str = "owner", *, writer=None, checker=None) -> dict:
    """Write (AI), check against the Brand Brain, render and save one email. Fact-only template when no model."""
    root = Path(root)
    kit = get_brand_kit(root)
    payload = dict(payload or {})
    grounding = _grounding(root, kit, product_name=None)
    stage_info = None
    if payload.get("flow_key") == "replenishment":
        stage_info = _replenishment(root)
    email = _build_email(root, kit, grounding, payload, by, stage_info, writer=writer, checker=checker)
    email = _finish_email(root, email, grounding)
    _save_email(root, email)
    return email


def _starter_module(t: str, kit: dict, email: dict) -> dict:
    """Fields for a block the owner adds, filled from the same brand facts the email was built from."""
    by_id = {p["id"]: p for p in kit.get("products") or []}
    ids = [i for i in ((email.get("grounding") or {}).get("product_ids") or []) if i in by_id]
    products = [by_id[i] for i in ids] or [p for p in kit.get("products") or []][:5]
    f = _facts(kit, products[0] if products else None,
               {"occasion": email.get("occasion") or "", "goal": email.get("goal") or ""})
    f["flow_key"] = email.get("flow_key")
    angle = ((email.get("copy_plan") or {}).get("angle") or "")
    angle = "" if angle == "spotlight" else angle
    copy = _angle_copy(angle, f)
    offer = (email.get("grounding") or {}).get("offer_used") or None
    mods = _modules_for([t], kit, copy, f, products, offer, [], email.get("flow_key"), angle)
    found = next((m for m in mods if m.get("type") == t), None)
    return {k: v for k, v in (found or {}).items() if k != "type"}


def _revise_designed(root: Path, email: dict, payload: dict, by: str, *, writer=None, checker=None) -> dict | None:
    """Changes to an AI-designed email: a described change (AI redesigns with the current email in view), a switch to
    the block editor, or a new subject or preview. Returns None when the payload is for the block editor."""
    instruction = _clean(payload.get("instruction") or "")
    to_blocks = bool(payload.get("to_blocks"))
    block_edit = any(k in payload for k in ("module_index", "move", "remove", "add"))
    if not email.get("designed_html"):
        if instruction and not block_edit:
            raise ValueError("Describing a change works on AI-designed emails. Edit this one block by block, or "
                             "build it again with AI.")
        return None
    if block_edit and not to_blocks:
        raise ValueError(DESIGNED_EDIT_NOTE)
    kit = get_brand_kit(root)
    grounding = _grounding(root, kit)
    keep = {k: email.get(k) for k in ("id", "created_at", "name")}
    if to_blocks:
        new = _build_email(root, kit, grounding, {**(email.get("build_payload") or {}), "build": "blocks"}, by,
                           writer=writer, checker=checker)
        new.update({k: v for k, v in keep.items() if v})
    else:
        new = dict(email)
        if "subject" in payload:
            new["subject"] = brand_brain.strip_em_dashes(str(payload["subject"] or "")).strip()
        if "preview_text" in payload:
            new["preview_text"] = brand_brain.strip_em_dashes(str(payload["preview_text"] or "")).strip()
        if instruction:
            gr = email.get("grounding") or {}
            by_id = {p["id"]: p for p in kit.get("products") or []}
            chosen = [by_id[i] for i in gr.get("product_ids") or [] if i in by_id] or list(kit.get("products") or [])[:3]
            offer = gr.get("offer_used") or None
            f = _facts(kit, chosen[0] if chosen else None,
                       {"occasion": email.get("occasion") or "", "goal": email.get("goal") or ""})
            bp = dict(email.get("build_payload") or {})
            dz = _ai_designed_email(root, kit, bp, f, chosen, offer, [], email.get("flow_key"), email.get("step"),
                                    email.get("purpose") or "campaign", None, writer=writer, checker=checker,
                                    current_html=email["designed_html"], instruction=instruction)
            if not dz.get("ok"):
                raise ValueError(f"AI design was not reachable ({dz.get('error') or 'no reply'}), so the email was not "
                                 "changed. Try again, or switch it to the block editor.")
            new["designed_html"] = dz["html"]
            new["subject"] = dz["subject"] or new["subject"]
            new["preview_text"] = dz["preview"] or new["preview_text"]
            new["written_by"] = dz["meta"]
            new["notes"] = [f"Changed by AI: {instruction}"] + dz["notes"]
    new["updated_at"] = _now_iso()
    new["by"] = str(by or "owner")
    new = _finish_email(root, new, grounding, cards=False)
    _save_email(root, new)
    return new


def revise_email(root: Path, email_id: str, payload: dict, by: str = "owner", *, writer=None, checker=None) -> dict:
    """Change one module's fields, the subject or preview text, or move, remove or add a module. Re-checks."""
    root = Path(root)
    email = _load(root, "emails", email_id)
    payload = dict(payload or {})
    if email.get("designed_html") or payload.get("instruction"):
        done = _revise_designed(root, email, payload, by, writer=writer, checker=checker)
        if done is not None:
            return done
    mods = list(email.get("modules") or [])
    kit = None
    if "subject" in payload:
        email["subject"] = brand_brain.strip_em_dashes(str(payload["subject"] or "")).strip()
    if "preview_text" in payload:
        email["preview_text"] = brand_brain.strip_em_dashes(str(payload["preview_text"] or "")).strip()
    if "module_index" in payload and "fields" in payload:
        i = int(payload["module_index"])
        if not 0 <= i < len(mods):
            raise ValueError(f"module_index must be between 0 and {len(mods) - 1}.")
        fields = payload.get("fields") or {}
        if not isinstance(fields, dict):
            raise ValueError("fields must be an object")
        m = dict(mods[i])
        for k, v in fields.items():
            if k == "type":
                continue
            m[k] = _clean_obj(v)
        if m.get("type") == "offer" and ("headline" in fields or "code" in fields):
            m["source"] = "owner input"
        if m.get("type") == "proof" and "items" in fields:
            m["source"] = "owner input"
            for it in m.get("items") or []:
                if isinstance(it, dict) and not it.get("source"):
                    it["source"] = "owner input"
        if m.get("type") == "product_grid" and "product_ids" in fields:
            kit = kit or get_brand_kit(root)
            by_id = {p["id"]: p for p in kit.get("products") or []}
            m["items"] = [_product_card(by_id[x], kit.get("store_url") or "") for x in m.get("product_ids") or [] if x in by_id]
        if m.get("type") == "product_feature" and "product_id" in fields:
            kit = kit or get_brand_kit(root)
            p = next((x for x in kit.get("products") or [] if x["id"] == m.get("product_id")), None)
            if not p:
                raise ValueError("Unknown product id. Use the ids from the brand kit.")
            card = _product_card(p, kit.get("store_url") or "")
            m.update({"title": card["title"], "price": card["price"], "image": card["image"],
                      "image_url": _img_src(card["image"]), "cta_url": card["url"],
                      "price_source": (p.get("sources") or {}).get("price", "")})
        mods[i] = m
    if "move" in payload:
        mv = payload.get("move") or {}
        if not isinstance(mv, dict):
            raise ValueError("move needs index and direction (up or down), or from and to.")
        try:
            a = int(mv["index"] if mv.get("index") is not None else mv.get("from"))
            if mv.get("to") is not None:
                b = int(mv["to"])
            else:
                b = a + (-1 if str(mv.get("direction") or "").lower() == "up" else 1)
        except (TypeError, ValueError, KeyError):
            raise ValueError("move needs index and direction (up or down), or from and to.") from None
        if not (0 <= a < len(mods) and 0 <= b < len(mods)):
            raise ValueError("That block cannot move further.")
        mods.insert(b, mods.pop(a))
    if "remove" in payload:
        rm = payload["remove"]
        i = int(rm.get("index")) if isinstance(rm, dict) else int(rm)
        if not 0 <= i < len(mods):
            raise ValueError("remove must be a module index.")
        if mods[i].get("type") == "footer":
            raise ValueError("The footer holds the unsubscribe link and the address, so it cannot be removed.")
        mods.pop(i)
    if "add" in payload:
        add = payload.get("add") or {}
        t = str(add.get("type") or "")
        if t not in MODULE_TYPES:
            raise ValueError(f"add needs a module type: {', '.join(MODULE_TYPES)}.")
        if t == "footer" and any(m.get("type") == "footer" for m in mods):
            raise ValueError("The email already has a footer.")
        fields = add.get("fields") or {}
        if not fields:   # a new block starts from the brand's own facts, not empty boxes
            kit = kit or get_brand_kit(root)
            fields = _starter_module(t, kit, email)
        new = {"type": t, **{k: _clean_obj(v) for k, v in fields.items() if k != "type"}}
        if t in ("offer", "proof") and not new.get("source") and (new.get("headline") or new.get("items")):
            new["source"] = "owner input"
        idx = add.get("index")
        footer_at = next((j for j, x in enumerate(mods) if x.get("type") == "footer"), len(mods))
        idx = footer_at if idx is None else max(0, min(int(idx), len(mods)))
        mods.insert(idx, new)
    email["modules"] = mods
    email["updated_at"] = _now_iso()
    email["by"] = str(by or "owner")
    kit = kit or get_brand_kit(root)
    grounding = _grounding(root, kit)
    email = _finish_email(root, email, grounding, cards=False)
    _save_email(root, email)
    return email


_MOBILE_FORCE = """
.wrap{width:100%!important;max-width:100%!important;}
.px{padding-left:22px!important;padding-right:22px!important;}
.col{display:block!important;width:100%!important;max-width:100%!important;padding:0 0 18px 0!important;}
.gap{display:none!important;}
.h1{font-size:28px!important;line-height:34px!important;}
.img-full{width:100%!important;max-width:100%!important;height:auto!important;}
body{max-width:390px!important;margin:0 auto!important;}
"""
_DARK_FORCE = """
.dm-bg{background-color:#121212!important;}
.dm-card{background-color:#1C1C1E!important;}
.dm-text{color:#F2F2F2!important;}
.dm-muted{color:#B8B8BC!important;}
"""


def render_email_preview(root: Path, email_id: str, mode: str = "desktop") -> str:
    """The saved email's HTML, as a desktop, mobile (390px, stacked columns) or dark mode preview."""
    email = _load(Path(root), "emails", email_id)
    html_doc = email.get("html") or _render_html(email)
    mode = str(mode or "desktop").lower()
    if mode not in ("desktop", "mobile", "dark"):
        raise ValueError("mode must be desktop, mobile or dark")
    # the preview shows what a reader with no saved name sees; Klaviyo fills the tag on send
    html_doc = re.sub(r"""\{\{\s*(?:person\.)?first_name\s*\|\s*default\s*:\s*['"]([^'"]*)['"]\s*\}\}""",
                      lambda m: _html.escape(m.group(1)), html_doc)
    if mode == "mobile":
        html_doc = html_doc.replace("</head>", f"<style>{_MOBILE_FORCE}</style>\n</head>", 1)
    elif mode == "dark":
        html_doc = html_doc.replace("</head>", f"<style>{_DARK_FORCE}</style>\n</head>", 1)
    return html_doc


def export_email(root: Path, email_id: str, fmt: str = "html") -> tuple[bytes, str, str]:
    email = _load(Path(root), "emails", email_id)
    fmt = str(fmt or "html").lower()
    base = _slug(email.get("name") or email["id"], "email")
    if fmt == "html":
        return (email.get("html") or _render_html(email)).encode("utf-8"), "text/html; charset=utf-8", f"{base}.html"
    if fmt == "json":
        return json.dumps(email, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", f"{base}.json"
    raise ValueError("format must be html or json")


# ------------------------------------------------------------------ email checks

_SPAM_WORDS = ("act now", "100% free", "risk-free", "risk free", "click here", "cash bonus", "winner", "you have been selected",
               "congratulations", "earn money", "make money", "no cost", "lowest price", "once in a lifetime",
               "urgent", "limited time only", "buy now!!!", "$$$", "free!!!", "guaranteed income", "double your")


def lint_email(email: dict, grounding: dict | None = None) -> dict:
    """Every PRD-08 email check: errors block a push, warnings are advice. Returns {ok, errors, warnings, stats}."""
    email = email or {}
    errors: list[dict] = []
    warnings: list[dict] = []

    def err(rule, msg):
        errors.append({"rule": rule, "message": msg})

    def warn(rule, msg):
        warnings.append({"rule": rule, "message": msg})

    html_doc = str(email.get("html") or "") or _render_html(email)
    subject = str(email.get("subject") or "")
    preview = str(email.get("preview_text") or "")
    size = len(html_doc.encode("utf-8"))
    mods = [m for m in email.get("modules") or [] if isinstance(m, dict)]

    if not subject.strip():
        err("subject_missing", "Add a subject line.")
    elif len(subject) > SUBJECT_MAX:
        err("subject_length", f"The subject is {len(subject)} characters. Keep it under {SUBJECT_MAX}; under "
                              f"{SUBJECT_WARN} reads in full on phones.")
    elif len(subject) > SUBJECT_WARN:
        warn("subject_length", f"The subject is {len(subject)} characters. Phones cut it near {SUBJECT_WARN}.")
    if subject and subject.isupper() and len(subject) > 8:
        warn("subject_caps", "The subject is all capitals, which spam filters and readers dislike.")
    if not preview.strip():
        err("preview_missing", "Add preview text. It is the second line people see in the inbox.")
    elif not PREVIEW_MIN <= len(preview) <= PREVIEW_MAX:
        warn("preview_length", f"Preview text is {len(preview)} characters. Aim for {PREVIEW_MIN} to {PREVIEW_MAX}.")

    if size > EMAIL_MAX_BYTES:
        err("html_size", f"The email is {size // 1024} KB. Gmail clips emails over 102 KB, which hides the footer.")
    elif size > 90 * 1024:
        warn("html_size", f"The email is {size // 1024} KB, close to Gmail's 102 KB clip line.")

    imgs = re.findall(r"<img\b[^>]*>", html_doc, re.I)
    for tag in imgs:
        src = (re.search(r'src="([^"]*)"', tag) or [None, ""])[1]
        if not re.search(r'\balt="[^"]+"', tag):
            err("alt_text", f"An image has no alt text ({src[:60]}). Screen readers and blocked images need it.")
        if not re.search(r'\bwidth="\d+"', tag):
            err("image_width", f"An image has no width ({src[:60]}). Outlook shows it full size without one.")
        if src.startswith("http://"):
            warn("image_http", f"An image loads over http ({src[:60]}). Use an https link.")
        elif src.startswith("/") or not src.startswith("http"):
            warn("image_local", "An image is a local Brand Brain file. Upload it to Klaviyo or give it a public https "
                                "link before this email is sent.")
        if re.search(r"\.webp(\?|$)", src, re.I) or "format=webp" in src:
            warn("image_webp", "An image is WebP, which Outlook does not show. Use JPG or PNG for email.")
    for m in mods:
        img = m.get("image") or {}
        if isinstance(img, dict) and str(img.get("format") or "").lower() == "webp" and \
                not any(w["rule"] == "image_webp" for w in warnings):
            warn("image_webp", "An image is WebP, which Outlook does not show. Use JPG or PNG for email.")

    hrefs = re.findall(r'<a\b[^>]*href="([^"]*)"', html_doc, re.I)
    for h in hrefs:
        if h.startswith("http://"):
            err("link_http", f"A link uses http ({h[:60]}). Use https.")
        elif h in ("", "#"):
            err("link_missing", "A button or link has no address.")
    buttons = re.findall(r'<td[^>]*data-cta="primary"[^>]*>\s*<a[^>]*href="([^"]*)"', html_doc, re.I)
    dests = {b for b in buttons if b and b != "#"}
    if not buttons and (email.get("purpose") or "campaign") != "plain":
        err("cta_missing", "Add one clear button so readers know what to do next.")
    elif len(dests) > 1:
        warn("cta_count", f"The buttons go to {len(dests)} different places. One main action converts best.")

    text_lower = f"{subject} {preview} {_copy_text(email)}".lower()
    hits = [w for w in _SPAM_WORDS if w in text_lower]
    if hits:
        warn("spam_words", f"Words that trip spam filters: {', '.join(hits[:5])}.")
    if subject.count("!") >= 2:
        warn("spam_punctuation", "More than one exclamation mark in the subject looks like spam.")

    blob = json.dumps({k: email.get(k) for k in ("subject", "preview_text", "modules")}, ensure_ascii=False) + \
        str(email.get("text_version") or "")
    if EM_DASH in blob or EM_DASH in html_doc:
        err("em_dash", "Remove the em dashes. Use a comma, a period or a plain hyphen.")

    g = grounding if isinstance(grounding, dict) else _min_grounding(email)
    quality = brand_grounding.lint_copy_quality(_copy_text(email), g)
    for v in quality.get("violations") or []:
        msg = f"{str(v.get('rule')).replace('_', ' ').capitalize()}: '{v.get('match')}'. {v.get('fix_hint')}"
        (err if v.get("severity") == "error" else warn)(f"copy_{v.get('rule')}", msg)

    gr = email.get("grounding") or {}
    allowed_offers = {(_clean(o.get("text"))).lower() for o in gr.get("offers") or []}
    used = gr.get("offer_used") or {}
    if used and used.get("text"):
        allowed_offers.add(_clean(used["text"]).lower())
    allowed_quotes = {_clean(q.get("quote")).lower() for q in gr.get("proof") or []}
    offer_mods = [m for m in mods if m.get("type") == "offer" and m.get("headline")]
    for m in offer_mods:
        src = str(m.get("source") or "")
        if not src:
            err("offer_source", "The offer has no source. Offers must come from the Brand Brain, the store or you.")
        elif src != "owner input" and _clean(m.get("headline")).lower() not in allowed_offers:
            err("offer_source", "The offer text does not match any offer in the Brand Brain. Fix it or mark it as "
                                "your own input.")
    for m in mods:
        if m.get("type") != "proof":
            continue
        for it in m.get("items") or []:
            src = str(it.get("source") or m.get("source") or "")
            if not src:
                err("proof_source", "A review has no source. Reviews must be real and traceable.")
            elif src != "owner input" and _clean(it.get("quote")).lower() not in allowed_quotes:
                err("proof_source", "A review does not match any review in the Brand Brain. Use the real words.")
    if not any(m.get("type") == "proof" and m.get("items") for m in mods) and not allowed_quotes:
        warn("proof_missing", "There are no customer reviews in the Brand Brain yet, so this email has no proof.")
    if not offer_mods and not allowed_offers:
        warn("offer_missing", "No offer is in the Brand Brain and none was given, so this email has no offer.")

    if "{% unsubscribe" not in html_doc:
        err("unsubscribe", "The footer needs the Klaviyo unsubscribe tag {% unsubscribe %}.")
    footer = next((m for m in mods if m.get("type") == "footer"), None)
    if not footer or not str(footer.get("address") or "").strip():
        err("address", "The footer needs a postal address line (the law in most markets).")
    if "color-scheme" not in html_doc:
        err("dark_mode_meta", "Add the color-scheme meta tags so dark mode renders on purpose.")
    if not re.search(r'display:none[^"]*max-height:0', html_doc):
        warn("preheader", "The hidden preheader block is missing.")

    words = len(re.findall(r"[A-Za-z0-9']+", re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|head)[^>]*>.*?</\1>", " ", html_doc))))
    n_img = len(imgs)
    ratio = round(words / n_img, 1) if n_img else None
    if n_img and words < 50:
        warn("image_text_balance", f"Only {words} words of text with {n_img} images. Image-heavy emails land in "
                                   "spam more often and say nothing when images are blocked.")
    elif n_img and ratio is not None and ratio < 20:
        warn("image_text_balance", f"About {ratio} words per image. Add text so the email reads with images off.")

    stats = {"bytes": size, "kb": round(size / 1024, 1), "subject_chars": len(subject), "preview_chars": len(preview),
             "images": n_img, "links": len(hrefs), "buttons": len(buttons), "words": words,
             "words_per_image": ratio, "copy_score": quality.get("score"),
             "copy_grounding_hits": quality.get("grounding_hits") or []}
    return _clean_obj({"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats})


# ------------------------------------------------------------------ SMS, WhatsApp and push checks

_GSM_BASIC = set("@\u00a3$\u00a5\u00e8\u00e9\u00f9\u00ec\u00f2\u00c7\n\u00d8\u00f8\r\u00c5\u00e5\u0394_\u03a6\u0393\u039b\u03a9\u03a0\u03a8\u03a3\u0398\u039e"
                 "\u00c6\u00e6\u00df\u00c9 !\"#\u00a4%&'()*+,-./0123456789:;<=>?\u00a1ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                 "\u00c4\u00d6\u00d1\u00dc\u00a7\u00bfabcdefghijklmnopqrstuvwxyz\u00e4\u00f6\u00f1\u00fc\u00e0")
_GSM_EXT = set("^{}\\[~]|\u20ac\f")

_SMS_RULES = {
    "US": {"opt_out_required": True, "opt_out_text": "Reply STOP to opt out",
           "quiet_hours": "Send between 8am and 9pm in the customer's time zone (TCPA).",
           "consent": "Written consent before any marketing text."},
    "UK": {"opt_out_required": True, "opt_out_text": "Text STOP to opt out",
           "quiet_hours": "Avoid texts between 9pm and 8am.", "consent": "Opt-in consent (PECR)."},
    "EU": {"opt_out_required": True, "opt_out_text": "Reply STOP to opt out",
           "quiet_hours": "Avoid texts between 9pm and 8am local time.", "consent": "Opt-in consent (GDPR, ePrivacy)."},
    "IN": {"opt_out_required": False, "opt_out_text": "",
           "quiet_hours": "Promotional SMS only between 10am and 9pm (TRAI).",
           "consent": "DLT registered header and template; numbers on the DND list do not get promotional SMS.",
           "header_promotional": r"^\d{6}$", "header_service": r"^[A-Za-z]{6}$"},
    "global": {"opt_out_required": False, "opt_out_text": "Reply STOP to opt out",
               "quiet_hours": "Avoid texts between 9pm and 8am in the customer's time zone.",
               "consent": "Get opt-in consent before any marketing text."},
}


def _quiet_text(q) -> str:
    """{'start': '08:00', 'end': '21:00', 'timezone': 'recipient_local'} -> a plain sentence."""
    if isinstance(q, str):
        return q
    if not isinstance(q, dict) or not q.get("start"):
        return ""
    tz = str(q.get("timezone") or "")
    tz = "the customer's local time" if tz in ("recipient_local", "") else tz
    who = " (promotional texts)" if q.get("applies_to") == "promotional" else ""
    out = f"Send only between {q['start']} and {q.get('end')} in {tz}{who}."
    safe = q.get("safe_window") or {}
    if safe.get("start"):
        out += f" {safe['start']} to {safe.get('end')} is safe everywhere."
    return out


def _sms_rules(jur: str) -> tuple[dict, str]:
    """Built-in SMS rules per market, overridden by knowledge/retention/compliance.json when it is there."""
    base = dict(_SMS_RULES.get(jur) or _SMS_RULES["global"])
    comp = (_knowledge_optional("compliance").get("sms") or {}).get(jur) or {}
    src = "built-in"
    if not isinstance(comp, dict) or not comp:
        return base, src
    src = "knowledge/retention/compliance.json"
    if isinstance(comp.get("consent"), str) and comp["consent"]:
        base["consent"] = comp["consent"]
    q = _quiet_text(comp.get("quiet_hours"))
    if q:
        base["quiet_hours"] = q
    oo = comp.get("opt_out")
    if isinstance(oo, dict):
        req = str(oo.get("required_text") or "").strip()
        literal = bool(re.match(r"(?i)^(reply|text|send)\b", req)) and len(req) <= 40
        base["opt_out_text"] = req if literal else ""
        base["opt_out_keywords"] = [str(k) for k in oo.get("keywords") or []]
        if jur != "IN":
            base["opt_out_required"] = bool(req)
        else:
            base["opt_out_note"] = req
    if "brand_name_required" in comp:
        base["brand_name_required"] = bool(comp["brand_name_required"])
    sender = comp.get("sender") or {}
    if jur == "IN" and sender.get("header_length"):
        n = int(sender["header_length"])
        base["header_promotional"] = rf"^\d{{{n}}}$"
        base["header_service"] = rf"^[A-Za-z]{{{n}}}$"
    base["cards"] = [str(c) for c in comp.get("cards") or []]
    return base, src


def sms_stats(text: str) -> dict:
    t = str(text or "")
    gsm = all(ch in _GSM_BASIC or ch in _GSM_EXT for ch in t)
    if gsm:
        units = sum(2 if ch in _GSM_EXT else 1 for ch in t)
        segs = 1 if units <= 160 else math.ceil(units / 153)
        per = 160 if segs == 1 else 153
    else:
        units = len(t.encode("utf-16-le")) // 2
        segs = 1 if units <= 70 else math.ceil(units / 67)
        per = 70 if segs == 1 else 67
    bad = sorted({ch for ch in t if ch not in _GSM_BASIC and ch not in _GSM_EXT})
    return {"characters": len(t), "bytes": len(t.encode("utf-8")), "encoding": "GSM-7" if gsm else "Unicode (UCS-2)",
            "units": units, "segments": segs if t else 0, "per_segment": per, "non_gsm_characters": bad[:12]}


def lint_sms(text, jurisdiction: str = "global", kind: str = "promotional", *, brand_name: str | None = None,
             header: str | None = None) -> dict:
    """SMS checks: encoding and segments, brand name, opt-out, quiet hours note, India DLT form, links.

    `text` may be the SMS text or a message's sms dict ({text, header, brand_name})."""
    if isinstance(text, dict):
        header = header if header is not None else text.get("header") or text.get("dlt_header")
        brand_name = brand_name if brand_name is not None else text.get("brand_name")
        text = text.get("text") or ""
    text = str(text or "")
    jur = str(jurisdiction or "global").strip()
    jur = {"in": "IN", "us": "US", "uk": "UK", "gb": "UK", "eu": "EU"}.get(jur.lower(), jur)
    if jur not in JURISDICTIONS:
        jur = "global"
    kind = str(kind or "promotional").lower()
    rules, rules_src = _sms_rules(jur)
    errors: list[dict] = []
    warnings: list[dict] = []
    st = sms_stats(text)
    links = re.findall(r"https?://\S+", text)
    st.update({"links": len(links), "jurisdiction": jur, "kind": kind, "rules_source": rules_src,
               "quiet_hours": rules.get("quiet_hours"), "consent": rules.get("consent")})

    if not text.strip():
        errors.append({"rule": "empty", "message": "The SMS has no text."})
    if EM_DASH in text:
        errors.append({"rule": "em_dash", "message": "Remove the em dash. It also turns the text into Unicode."})
    if st["encoding"] != "GSM-7" and text:
        warnings.append({"rule": "unicode", "message": f"These characters switch the SMS to Unicode, which fits 70 "
                         f"characters a part instead of 160: {' '.join(st['non_gsm_characters'])}"})
    if st["segments"] > 3:
        errors.append({"rule": "segments", "message": f"This SMS is {st['segments']} parts. Keep it to 3 or fewer; "
                                                      "each part is billed."})
    elif st["segments"] > 1:
        warnings.append({"rule": "segments", "message": f"This SMS is {st['segments']} parts, and each part is billed."})
    if brand_name and brand_name.lower() not in text.lower():
        errors.append({"rule": "brand_name", "message": f"Start with the brand name ({brand_name}) so people know who "
                                                        "is texting."})
    elif not brand_name:
        warnings.append({"rule": "brand_name", "message": "Make sure the brand name is in the text."})
    has_opt_out = bool(re.search(r"\b(stop|unsubscribe|opt[ -]?out)\b", text, re.I))
    if kind == "promotional" and not has_opt_out:
        if rules.get("opt_out_required"):
            errors.append({"rule": "opt_out", "message": f"Add opt-out text, for example '{rules.get('opt_out_text')}'."})
        elif jur == "IN":
            warnings.append({"rule": "opt_out", "message": "Add the opt-out line your DLT operator gives (for example "
                                                           "a number to text or call to stop) to the template."})
        else:
            warnings.append({"rule": "opt_out", "message": "Add opt-out text such as 'Reply STOP to opt out'."})
    if len(links) > 1:
        warnings.append({"rule": "links", "message": "Use one link. More links look like spam to carriers."})
    for u in links:
        if u.startswith("http://"):
            errors.append({"rule": "link_http", "message": f"Use an https link ({u[:50]})."})
    if jur == "IN":
        other_vars = re.findall(r"\{\{.*?\}\}|\{%.*?%\}|\[[A-Za-z _]{2,30}\]|(?<!#)\{[A-Za-z_][A-Za-z0-9_ ]*\}(?!#)", text)
        if other_vars:
            errors.append({"rule": "dlt_variables", "message": "India DLT templates need {#var#} for every variable, "
                                                               f"not {other_vars[0]}."})
        st["dlt_variables"] = text.count("{#var#}")
        hdr = str(header or "").strip()
        pat = rules.get("header_promotional") if kind == "promotional" else rules.get("header_service")
        if not hdr:
            errors.append({"rule": "dlt_header", "message": "Add your DLT registered sender header (6 characters). "
                                                            "India does not deliver SMS without it."})
        elif pat and not re.fullmatch(pat, hdr):
            want = "6 digits" if kind == "promotional" else "6 letters"
            errors.append({"rule": "dlt_header", "message": f"A {kind} DLT header is {want}; '{hdr}' does not fit."})
        if links:
            warnings.append({"rule": "dlt_links", "message": "Register this link with your DLT operator (URL "
                                                             "whitelisting), or the SMS is blocked."})
        st["dlt_note"] = "Each {#var#} can hold up to 30 characters when the SMS is sent."
    warnings.append({"rule": "quiet_hours", "message": str(rules.get("quiet_hours") or "")})
    return _clean_obj({"ok": not errors, "errors": errors, "warnings": warnings, "stats": st})


_WA_VAR_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")


def _wa_example_list(examples, part: str) -> list:
    if isinstance(examples, dict) and part in examples:
        ex = examples[part]
    elif isinstance(examples, dict) and any(k in examples for k in ("header", "body", "buttons")):
        ex = []
    elif part != "body":
        ex = []
    else:
        ex = examples
    if isinstance(ex, list) and ex and isinstance(ex[0], list):
        ex = ex[0]
    if isinstance(ex, dict):
        return [ex.get(str(i)) or ex.get(i) for i in range(1, len(ex) + 1)]
    return list(ex or [])


def lint_whatsapp(template: dict) -> dict:
    """WhatsApp template checks: name, category, lengths, numbered variables with examples, buttons."""
    t = template or {}
    if isinstance(t.get("whatsapp"), dict):
        t = t["whatsapp"]
    errors: list[dict] = []
    warnings: list[dict] = []

    def err(rule, msg):
        errors.append({"rule": rule, "message": msg})

    def warn(rule, msg):
        warnings.append({"rule": rule, "message": msg})

    name = str(t.get("name") or "")
    if not re.fullmatch(r"[a-z0-9_]{1,512}", name):
        err("name", "Template names use lowercase letters, numbers and underscores only, like order_update_1.")
    category = str(t.get("category") or "").upper()
    if category not in ("MARKETING", "UTILITY", "AUTHENTICATION"):
        err("category", "Category must be marketing, utility or authentication.")
    if not str(t.get("language") or "").strip():
        warn("language", "Set the template language, for example en.")
    body = str(t.get("body") or "")
    header = t.get("header")
    htxt = str((header or {}).get("text") if isinstance(header, dict) else (header or ""))
    footer = str(t.get("footer") or "")
    if not body.strip():
        err("body_missing", "The template has no body text.")
    if len(body) > 1024:
        err("body_length", f"The body is {len(body)} characters; WhatsApp allows 1024.")
    if len(htxt) > 60:
        err("header_length", f"The header is {len(htxt)} characters; WhatsApp allows 60.")
    if len(footer) > 60:
        err("footer_length", f"The footer is {len(footer)} characters; WhatsApp allows 60.")
    if _WA_VAR_RE.search(footer):
        err("footer_variable", "A footer cannot hold a variable.")
    if EM_DASH in f"{body}{htxt}{footer}":
        err("em_dash", "Remove the em dashes.")
    nums = [int(x) for x in _WA_VAR_RE.findall(body)]
    order_seen = list(dict.fromkeys(nums))
    if nums:
        if sorted(set(nums)) != list(range(1, max(nums) + 1)):
            err("variable_numbers", "Number the variables {{1}}, {{2}} and so on with no gaps.")
        elif order_seen != sorted(order_seen):
            err("variable_order", "Variables must appear in order: {{1}} before {{2}}.")
        stripped = body.strip()
        if _WA_VAR_RE.match(stripped) or re.search(r"\{\{\s*\d+\s*\}\}[.!?]?$", stripped):
            err("variable_edge", "A variable cannot be the very first or last thing in the body. Add words around it.")
        if re.search(r"\{\{\s*\d+\s*\}\}\s*\{\{\s*\d+\s*\}\}", body):
            warn("variable_adjacent", "Two variables sit side by side. Meta often rejects that; put words between them.")
        words = len(re.findall(r"[A-Za-z0-9']+", _WA_VAR_RE.sub(" ", body)))
        if words < 3 * len(set(nums)):
            warn("variable_ratio", "Too many variables for the amount of text. Meta rejects templates that are mostly "
                                   "variables.")
        ex = _wa_example_list(t.get("examples") or {}, "body")
        for i in range(1, max(nums) + 1):
            if len(ex) < i or not str(ex[i - 1] or "").strip():
                err("examples", f"Add an example value for {{{{{i}}}}}. Meta needs one for every variable.")
    hnums = _WA_VAR_RE.findall(htxt)
    if len(hnums) > 1:
        err("header_variables", "A header can hold one variable at most.")
    elif hnums and not _wa_example_list(t.get("examples") or {}, "header"):
        err("examples", "Add an example value for the header variable.")
    buttons = [b for b in t.get("buttons") or [] if isinstance(b, dict)]
    kinds = []
    for b in buttons:
        btype = str(b.get("type") or "quick_reply").upper()
        btype = {"QUICK_REPLY": "QUICK_REPLY", "URL": "URL", "PHONE_NUMBER": "PHONE_NUMBER", "PHONE": "PHONE_NUMBER",
                 "COPY_CODE": "COPY_CODE"}.get(btype, btype)
        kinds.append(btype)
        label = str(b.get("text") or "")
        if btype != "COPY_CODE" and not 1 <= len(label) <= 25:
            err("button_label", "Each button label is 1 to 25 characters.")
        if btype == "URL":
            u = str(b.get("url") or "")
            if not u.startswith("https://"):
                err("button_url", "Link buttons need an https link.")
            if _WA_VAR_RE.search(u) and not (b.get("example") or ((t.get("examples") or {}).get("buttons") or {}).get(label)):
                err("examples", f"Add an example for the variable in the '{label}' button link.")
    if len(buttons) > 10 or kinds.count("URL") > 2 or kinds.count("PHONE_NUMBER") > 1 or kinds.count("COPY_CODE") > 1:
        err("buttons", "Too many buttons: at most 10 in all, 2 links, 1 call button and 1 copy code button.")
    qr = [i for i, k in enumerate(kinds) if k == "QUICK_REPLY"]
    if qr and qr != list(range(qr[0], qr[-1] + 1)):
        err("buttons_grouping", "Quick reply buttons must sit together.")
    if category == "MARKETING" and not any(re.search(r"stop|unsubscribe", str(b.get("text") or ""), re.I) for b in buttons) \
            and not re.search(r"stop|unsubscribe|opt out", f"{body} {footer}", re.I):
        warn("opt_out", "Marketing templates should offer a way out, such as a 'Stop promotions' quick reply.")
    stats = {"name": name, "category": category, "body_chars": len(body), "header_chars": len(htxt),
             "footer_chars": len(footer), "variables": len(set(nums)), "buttons": len(buttons),
             "bytes": len(body.encode("utf-8"))}
    return _clean_obj({"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats})


def lint_push(push: dict) -> dict:
    """Push checks: title up to 50 characters, body up to 150, https deep link and image."""
    p = push or {}
    if isinstance(p.get("push"), dict):
        p = p["push"]
    title, body = str(p.get("title") or ""), str(p.get("body") or "")
    url, image = str(p.get("url") or ""), str(p.get("image") or "")
    errors: list[dict] = []
    warnings: list[dict] = []
    if not body.strip():
        errors.append({"rule": "body_missing", "message": "The push has no body text."})
    if len(title) > 50:
        errors.append({"rule": "title_length", "message": f"The title is {len(title)} characters; keep it to 50."})
    if not title.strip():
        warnings.append({"rule": "title_missing", "message": "Add a short title; it is the first thing people read."})
    if len(body) > 150:
        errors.append({"rule": "body_length", "message": f"The body is {len(body)} characters; keep it to 150."})
    if not url:
        warnings.append({"rule": "url_missing", "message": "Add a link so a tap opens the right page."})
    elif not url.startswith("https://"):
        errors.append({"rule": "url_https", "message": "The link must start with https://."})
    if image and not image.startswith("https://"):
        errors.append({"rule": "image_https", "message": "The image must be an https link."})
    if EM_DASH in f"{title}{body}":
        errors.append({"rule": "em_dash", "message": "Remove the em dashes."})
    stats = {"title_chars": len(title), "body_chars": len(body), "has_url": bool(url), "has_image": bool(image),
             "bytes": len(f"{title}{body}".encode("utf-8"))}
    return _clean_obj({"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats})


# ------------------------------------------------------------------ messages

_ASCII_MAP = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", EM_DASH: "-",
              "\u2026": "...", "\u00a0": " ", "\u20b9": "Rs "}


def _gsm_safe(text: str) -> str:
    s = str(text or "")
    for a, b in _ASCII_MAP.items():
        s = s.replace(a, b)
    return re.sub(r"\s{2,}", " ", s).strip()


def _lint_message(msg: dict) -> dict:
    kind = msg.get("kind")
    if kind == "sms":
        return lint_sms(msg.get("sms") or {}, jurisdiction=msg.get("jurisdiction") or "global",
                        kind=(msg.get("sms") or {}).get("kind") or "promotional",
                        brand_name=(msg.get("grounding") or {}).get("brand_name") or None)
    if kind == "whatsapp":
        return lint_whatsapp(msg.get("whatsapp") or {})
    return lint_push(msg.get("push") or {})


def _copy_lint_messages(res: dict, text: str, grounding: dict | None) -> dict:
    q = brand_grounding.lint_copy_quality(text, grounding)
    for v in q.get("violations") or []:
        res.setdefault("errors", []).append({"rule": f"copy_{v.get('rule')}",
                                             "message": f"{v.get('match')}: {v.get('fix_hint')}"})
    res["ok"] = not res.get("errors")
    return res


_AI_MSG_SCHEMA = {
    "sms": '{"sms": "the message line, under 110 characters; no link, no brand prefix and no opt-out text (they are '
           'added for you)", "why": "one line"}',
    "whatsapp": '{"whatsapp_body": "the message, under 600 characters, starting with a greeting that uses {{1}} for '
                'the first name; no link (a button carries it)", "button": "button text, under 25 characters", '
                '"why": "one line"}',
    "push": '{"push_title": "under 50 characters", "push_body": "under 150 characters", "why": "one line"}',
}


def _ai_message(root: Path, kit: dict, channel: str, payload: dict, f: dict, product: dict | None, offer: dict | None,
                flow_key: str | None, step: int | None, jur: str, writer=None, checker=None) -> dict:
    from core.engine import ai_writer
    what = f"step {step} of the {flow_key.replace('_', ' ')} flow" if flow_key and step else (
        f"a {flow_key.replace('_', ' ')} message" if flow_key else "a campaign message")
    brief = [f"Write {what} as {'an SMS' if channel == 'sms' else 'a WhatsApp marketing template' if channel == 'whatsapp' else 'a push notification'} "
             f"for {kit.get('name') or 'the brand'}. Market rules: {jur}."]
    for label, val in (("Goal", f.get("goal") or payload.get("goal")), ("Occasion", f.get("occasion")),
                       ("Owner's brief", payload.get("brief")), ("This step's job", payload.get("step_goal")),
                       ("The whole flow", payload.get("flow_context"))):
        if val:
            brief.append(f"{label}: {_clean(val)}")
    if product:
        brief.append(f"Product: {product['id']}.")
    res = ai_writer.write_checked(
        root, job=channel, brief="\n".join(brief), facts=_ai_facts(kit, [product] if product else [], offer, f),
        voice=_ai_voice(kit), schema=_AI_MSG_SCHEMA[channel], offer_ok=bool(offer),
        banned_words=kit.get("banned_words") or [], banned_claims=kit.get("banned_claims") or [],
        writer=writer, checker=checker, max_tokens=1500)
    if not res["ok"]:
        return {"ok": False, "error": res.get("error") or "no reply"}
    data = res["data"]
    notes = ai_writer.drop_open(data, res["open_issues"])
    need = {"sms": ("sms",), "whatsapp": ("whatsapp_body",), "push": ("push_title", "push_body")}[channel]
    if any(not _clean(data.get(k) or "") for k in need):
        return {"ok": False, "error": "the AI draft left a required line empty after the Brand Brain check"}
    return {"ok": True, "data": {k: _clean(v) if isinstance(v, str) else v for k, v in data.items()}, "notes": notes,
            "meta": {"copy_source": "ai", "model": res.get("model") or "", "idea": _clean(data.get("why") or ""),
                     "checked_by": res.get("checked_by") or [], "issues_found": res.get("issues_found", 0),
                     "issues_fixed": res.get("issues_fixed", 0), "lines_removed": len(notes)}}


def _build_message(root: Path, kit: dict, grounding: dict, payload: dict, by: str, stage_info: dict | None = None,
                   *, writer=None, checker=None) -> dict:
    payload = dict(payload or {})
    channel = str(payload.get("channel") or "").strip().lower()
    if channel not in MESSAGE_CHANNELS:
        raise ValueError("channel must be sms, whatsapp or push")
    purpose = str(payload.get("purpose") or "campaign").strip().lower()
    flow_key = str(payload.get("flow_key") or "").strip() or None
    if flow_key and flow_key not in FLOW_KEYS:
        raise ValueError(f"Unknown flow '{flow_key}'.")
    if purpose == "flow" and not flow_key:
        raise ValueError("A flow message needs a flow_key.")
    jur = str(payload.get("jurisdiction") or kit.get("jurisdiction") or "global")
    jur = {"in": "IN", "us": "US", "uk": "UK", "eu": "EU"}.get(jur.lower(), jur)
    if jur not in JURISDICTIONS:
        jur = "global"
    step = payload.get("step")
    step = int(step) if isinstance(step, (int, float, str)) and str(step).strip().isdigit() else None
    by_id = {p["id"]: p for p in kit.get("products") or []}
    ids = [str(x) for x in payload.get("product_ids") or [] if str(x).strip()]
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise ValueError(f"Unknown product id: {', '.join(unknown)}.")
    product = by_id.get(ids[0]) if ids else by_id.get(kit.get("hero_product_id") or "")
    offer = _resolve_offer(kit, payload.get("offer"))
    fw_key = str(payload.get("framework") or "")
    angle = _ANGLE_BY_FRAMEWORK.get(fw_key, "") or (_ANGLE_BY_FLOW.get(flow_key or "", "") if flow_key else "")
    f = _facts(kit, product, payload, stage_info)
    f["flow_key"] = flow_key
    c = _angle_copy(angle, f)
    brand = kit.get("name") or ""
    link = f["url"] or kit.get("store_url") or ""
    now = _now_iso()
    msg: dict = {"id": _new_id("msg"), "kind": channel, "name": "", "purpose": purpose, "flow_key": flow_key,
                 "step": step, "jurisdiction": jur, "framework": fw_key, "angle": angle or "spotlight",
                 "product_ids": [product["id"]] if product else [], "offer": offer,
                 "grounding": {"brand_name": brand, "sources": {k: v for k, v in (kit.get("sources") or {}).items() if v},
                               "banned_words": kit.get("banned_words") or [],
                               "banned_claims": kit.get("banned_claims") or []},
                 "lint": {}, "cards": [], "notes": [], "created_at": now, "updated_at": now, "by": str(by or "owner")}
    tag = (flow_key or "campaign")
    msg["name"] = f"{brand} {tag.replace('_', ' ')} {channel}" + (f" step {step}" if step else "")
    ai = _ai_message(root, kit, channel, payload, f, product, offer, flow_key, step, jur, writer=writer, checker=checker)
    ai_body = None
    if ai.get("ok"):
        d = ai["data"]
        msg["copy_source"], msg["written_by"] = "ai", ai["meta"]
        msg["notes"].extend(ai["notes"])
        if channel == "sms":
            c["sms"] = d["sms"]
        elif channel == "whatsapp":
            ai_body = d["whatsapp_body"] if "{{1}}" in d["whatsapp_body"] else f"Hi {{{{1}}}}, {_lower_first(d['whatsapp_body'])}"
            if _clean(d.get("button") or ""):
                c["cta"] = _clean(d["button"])[:25]
        else:
            c["push_title"], c["push_body"] = d["push_title"], d["push_body"]
    else:
        msg["copy_source"], msg["written_by"] = "template", {"copy_source": "template", "why_template": ai.get("error")}
        msg["notes"].append(AI_OFF_NOTE.format(why=ai.get("error") or "no reply"))
    line = _polish(c["sms"], grounding)
    in_line = bool(offer) and ai.get("ok") and (str(offer.get("code") or "~~").lower() in line.lower()
                                                or str(offer.get("text") or "")[:24].lower() in line.lower())
    offer_line = f" {offer['text']}" if offer and not in_line else ""
    if channel == "sms":
        sms_kind = "promotional"
        if jur == "IN":
            body = f"{brand}: Hi {{#var#}}, {_lower_first(line)} {{#var#}}{offer_line}".strip()
            msg["notes"].append("India DLT form: the first {#var#} is the first name and the second is the link. "
                                "Register this exact template and its header with your DLT operator.")
        else:
            body = f"{brand}: {line[:1].upper()}{line[1:]} {link}{offer_line}".strip()
        rules, _ = _sms_rules(jur)
        if rules.get("opt_out_text") and not re.search(r"\bstop\b", body, re.I):
            body = f"{body} {rules['opt_out_text']}"
        body = _gsm_safe(body)
        header = _clean(payload.get("header") or payload.get("dlt_header") or "")
        msg["sms"] = {"text": body, "header": header, "kind": sms_kind, "link": link,
                      "template_type": "Promotional" if purpose == "campaign" else ""}
        if offer and offer.get("source") != "owner input":
            msg["notes"].append(f"The offer comes from {offer['source']}.")
        res = lint_sms(msg["sms"], jurisdiction=jur, kind=sms_kind, brand_name=brand or None)
        res = _copy_lint_messages(res, re.sub(r"https?://\S+|\{#var#\}", "", body), grounding)
    elif channel == "whatsapp":
        wa_line = _polish(f"{c['headline']}. {c['subhead']}".strip(". ") + ".", grounding) if c["subhead"] else \
            _polish(c["headline"] + ".", grounding)
        if ai_body:
            body = _polish(ai_body, grounding)
            wa_in = offer and (str(offer.get("code") or "~~").lower() in body.lower()
                               or str(offer.get("text") or "")[:24].lower() in body.lower())
            body += f" {offer['text']}" if offer and not wa_in else ""
        else:
            body = (f"Hi {{{{1}}}}, {_lower_first(wa_line)}"
                    + (f" {offer['text']}" if offer else "")
                    + f" Tap the button below to {_lower_first(c['cta']).rstrip('.')}.")
        name = re.sub(r"[^a-z0-9_]+", "_", f"{_slug(brand, 'brand')}_{tag}_{step or 1}".lower()).strip("_")[:60]
        buttons = []
        if link.startswith("https://"):
            buttons.append({"type": "URL", "text": c["cta"][:25], "url": link})
        buttons.append({"type": "QUICK_REPLY", "text": "Stop promotions"})
        msg["whatsapp"] = {"name": name, "category": "MARKETING", "language": "en",
                           "header": {"format": "TEXT", "text": brand[:60]} if brand else None,
                           "body": brand_brain.strip_em_dashes(body), "footer": "Reply STOP to opt out"[:60],
                           "buttons": buttons, "examples": {"body": ["Alex"]}}
        msg["notes"].append("The example value for {{1}} (the first name) is only shown to Meta's reviewers.")
        res = lint_whatsapp(msg["whatsapp"])
        res = _copy_lint_messages(res, _WA_VAR_RE.sub("", body), grounding)
    else:
        img = (product or {}).get("image") or {}
        msg["push"] = {"title": _clip(_polish(c["push_title"], grounding), 50),
                       "body": _clip(_polish(c["push_body"] + (offer_line if offer else ""), grounding), 150),
                       "url": link if link.startswith("https://") else "",
                       "image": img.get("url") if str(img.get("url") or "").startswith("https://") else ""}
        res = lint_push(msg["push"])
        res = _copy_lint_messages(res, f"# {msg['push']['title']}\n{msg['push']['body']}", grounding)
    msg["lint"] = res
    return msg


def generate_message(root: Path, payload: dict, by: str = "owner", *, writer=None, checker=None) -> dict:
    """Write (AI) and check one SMS, WhatsApp template or push against the Brand Brain and the market's rules."""
    root = Path(root)
    kit = get_brand_kit(root)
    grounding = _grounding(root, kit)
    stage_info = _replenishment(root) if (payload or {}).get("flow_key") == "replenishment" else None
    msg = _build_message(root, kit, grounding, payload, by, stage_info, writer=writer, checker=checker)
    msg["cards"] = _cards(root, f"{msg['kind']} {(msg.get('flow_key') or 'campaign').replace('_', ' ')} compliance copy", 4)
    msg = _clean_obj(msg)
    _write_json(_desk(root) / "messages" / f"{msg['id']}.json", msg)
    return msg


def revise_message(root: Path, message_id: str, payload: dict, by: str = "owner") -> dict:
    """Save the owner's edits to a message (sms, whatsapp or push fields, jurisdiction) and re-check it."""
    root = Path(root)
    msg = _load(root, "messages", message_id)
    payload = dict(payload or {})
    kind = msg.get("kind")
    if "jurisdiction" in payload and isinstance(payload["jurisdiction"], str):
        j = payload["jurisdiction"].strip()
        j = {"in": "IN", "us": "US", "uk": "UK", "eu": "EU"}.get(j.lower(), j)
        if j not in JURISDICTIONS:
            raise ValueError(f"jurisdiction must be one of: {', '.join(JURISDICTIONS)}")
        msg["jurisdiction"] = j
    part = payload.get(kind)
    if isinstance(part, str) and kind == "sms":
        part = {"text": part}
    if isinstance(part, dict):
        cur = dict(msg.get(kind) or {})
        cur.update(_clean_obj(part))
        msg[kind] = cur
    msg["lint"] = _lint_message(msg)
    msg["updated_at"] = _now_iso()
    msg["by"] = str(by or "owner")
    msg = _clean_obj(msg)
    _write_json(_desk(root) / "messages" / f"{msg['id']}.json", msg)
    return msg


def export_message(root: Path, message_id: str, fmt: str = "json") -> tuple[bytes, str, str]:
    msg = _load(Path(root), "messages", message_id)
    fmt = str(fmt or "json").lower()
    base = _slug(msg.get("name") or msg["id"], "message")
    if fmt == "json":
        return json.dumps(msg, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", f"{base}.json"
    mp = _platforms()
    if fmt == "dlt_csv":
        if msg.get("kind") != "sms":
            raise ValueError("The DLT export is for SMS messages.")
        return mp.export_dlt_csv([msg])
    if fmt == "bsp_json":
        if msg.get("kind") != "whatsapp":
            raise ValueError("The BSP export is for WhatsApp templates.")
        return mp.export_whatsapp_bsp_json([msg])
    raise ValueError("format must be json, dlt_csv or bsp_json")


def get_item(root: Path, item_id: str) -> dict:
    sid = _safe_id(item_id)
    for folder in ("emails", "flows", "messages"):
        data = _read_json(_desk(Path(root)) / folder / f"{sid}.json", None)
        if isinstance(data, dict):
            return data
    raise ValueError("No saved email, flow or message has that id.")


# ------------------------------------------------------------------ order data: stage and replenishment

def _duck(root: Path):
    db = Path(root) / "warehouse.duckdb"
    if not db.is_file():
        return None
    try:
        import duckdb
        return duckdb.connect(str(db), read_only=True)
    except Exception:
        return None


def _has_table(con, schema: str, table: str) -> bool:
    try:
        return bool(con.execute("SELECT 1 FROM information_schema.tables WHERE table_schema=? AND table_name=?",
                                [schema, table]).fetchone())
    except Exception:
        return False


def _monthly_numbers(root: Path, today: date | None = None) -> dict:
    today = today or date.today()
    this_month = today.strftime("%Y-%m")
    out = {"monthly_orders": None, "monthly_revenue": None, "months": [], "source": ""}
    con = _duck(root)
    if con is None:
        return out
    try:
        rows: list[tuple] = []
        if _has_table(con, "main", "store_monthly_report"):
            rows = con.execute("SELECT month, orders, revenue FROM main.store_monthly_report ORDER BY month DESC").fetchall()
            rows = [r for r in rows if str(r[0]) < this_month][:STAGE_MONTHS]
            if rows:
                out["source"] = "warehouse store_monthly_report (the store's own monthly report)"
        if not rows and _has_table(con, "main", "orders_enriched"):
            rows = con.execute(
                "SELECT strftime(order_date, '%Y-%m') m, count(DISTINCT order_id), "
                "sum(coalesce(net_revenue, price * quantity)) FROM main.orders_enriched "
                "GROUP BY 1 ORDER BY 1 DESC").fetchall()
            rows = [r for r in rows if str(r[0]) < this_month][:STAGE_MONTHS]
            if rows:
                out["source"] = "warehouse orders_enriched (store order lines)"
        if not rows and _has_table(con, "safe", "orders_daily"):
            rows = con.execute("SELECT strftime(date, '%Y-%m') m, sum(orders), sum(revenue) FROM safe.orders_daily "
                               "GROUP BY 1 ORDER BY 1 DESC").fetchall()
            rows = [r for r in rows if str(r[0]) < this_month][:STAGE_MONTHS]
            if rows:
                out["source"] = "warehouse safe.orders_daily"
    except Exception:
        rows = []
    finally:
        try:
            con.close()
        except Exception:
            pass
    if rows:
        orders = [float(r[1]) for r in rows if r[1] is not None]
        rev = [float(r[2]) for r in rows if r[2] is not None]
        out["months"] = [str(r[0]) for r in rows]
        out["monthly_orders"] = round(sum(orders) / len(orders), 1) if orders else None
        out["monthly_revenue"] = round(sum(rev) / len(rev), 2) if rev else None
    return out


def _stage_from(nums: dict, currency: str) -> tuple[str, str]:
    rank = {s: i for i, s in enumerate(STAGES)}
    picks: list[tuple[str, str]] = []
    o = nums.get("monthly_orders")
    if o is not None:
        st = "starting" if o < STAGE_ORDER_LINES[0] else ("growing" if o < STAGE_ORDER_LINES[1] else "established")
        picks.append((st, f"about {o:,.0f} orders a month"))
    r = nums.get("monthly_revenue")
    lines = STAGE_REVENUE_LINES.get(str(currency or "").upper())
    if r is not None and lines:
        st = "starting" if r < lines[0] else ("growing" if r < lines[1] else "established")
        picks.append((st, f"about {_money(r, currency)} of sales a month"))
    if not picks:
        return "starting", "No order data was found, so the plan starts with the first three flows."
    best = max(picks, key=lambda x: rank[x[0]])
    basis = " and ".join(p[1] for p in picks)
    return best[0], f"{basis} over {', '.join(nums.get('months') or [])} ({nums.get('source')})"


def _replenishment(root: Path) -> dict:
    """Median days between a customer's repeat orders of the same product, from the store's order lines."""
    gaps: list[int] = []
    per: dict[str, list[int]] = {}
    source = ""
    con = _duck(root)
    if con is not None:
        try:
            if _has_table(con, "main", "orders_enriched"):
                rows = con.execute(
                    "WITH l AS (SELECT customer_key c, coalesce(nullif(product_name, ''), sku) p, order_date d "
                    "FROM main.orders_enriched WHERE customer_key IS NOT NULL AND customer_key <> '' "
                    "AND coalesce(returned, false) = false GROUP BY 1, 2, 3), "
                    "g AS (SELECT p, date_diff('day', lag(d) OVER (PARTITION BY c, p ORDER BY d), d) gap FROM l) "
                    "SELECT p, gap FROM g WHERE gap IS NOT NULL").fetchall()
                for p, gap in rows:
                    if gap is not None and int(gap) >= MIN_GAP_DAYS:
                        gaps.append(int(gap))
                        per.setdefault(str(p), []).append(int(gap))
                source = "warehouse orders_enriched"
        except Exception:
            pass
        finally:
            try:
                con.close()
            except Exception:
                pass
    if not source:
        path = Path(root) / "inputs" / "order_lines.csv"
        if path.is_file():
            source = "inputs/order_lines.csv"
            seen: dict[tuple[str, str], list[date]] = {}
            try:
                with path.open(encoding="utf-8", newline="") as fh:
                    for r in csv.DictReader(fh):
                        cust = str(r.get("customer_id") or r.get("customer_key") or "").strip()
                        prod = str(r.get("product_name") or r.get("sku") or "").strip()
                        ts = str(r.get("order_ts") or r.get("order_date") or "")[:10]
                        if not cust or not prod or str(r.get("returned") or "").lower() == "true":
                            continue
                        try:
                            seen.setdefault((cust, prod), []).append(date.fromisoformat(ts))
                        except ValueError:
                            continue
            except (OSError, csv.Error):
                seen = {}
            for (_c, prod), ds in seen.items():
                ds = sorted(set(ds))
                for a, b in zip(ds, ds[1:]):
                    g = (b - a).days
                    if g >= MIN_GAP_DAYS:
                        gaps.append(g)
                        per.setdefault(prod, []).append(g)
    detail = sorted(({"product": p, "median_days": int(statistics.median(v)), "repeat_orders": len(v)}
                     for p, v in per.items() if len(v) >= MIN_PRODUCT_GAPS), key=lambda x: -x["repeat_orders"])[:8]
    if len(gaps) >= MIN_REPEAT_GAPS:
        return {"replenishment_days": int(statistics.median(gaps)), "replenishment_source": "orders",
                "repeat_gaps": len(gaps), "by_product": detail,
                "basis": f"median of {len(gaps)} gaps between repeat orders of the same product ({source})"}
    default = None
    try:
        bp = _blueprints()["flows"].get("replenishment") or {}
        first = (bp.get("steps") or [{}])[0]
        if first.get("delay_hours"):
            default = int(round(float(first["delay_hours"]) / 24)) + 5
    except RetentionKnowledgeMissing:
        pass
    return {"replenishment_days": default, "replenishment_source": "blueprint default", "repeat_gaps": len(gaps),
            "by_product": detail,
            "basis": (f"only {len(gaps)} repeat orders of the same product in {source}, so the default is used"
                      if source else "no order lines with customer ids, so the default is used")}


def _order_gap(root: Path) -> dict:
    """Median days between a customer's orders (any product). Winback starts at twice this gap."""
    gaps: list[int] = []
    source = ""
    con = _duck(root)
    if con is not None:
        try:
            if _has_table(con, "main", "orders_enriched"):
                rows = con.execute(
                    "WITH l AS (SELECT customer_key c, order_date d FROM main.orders_enriched WHERE customer_key IS "
                    "NOT NULL AND customer_key <> '' AND coalesce(returned, false) = false GROUP BY 1, 2), "
                    "g AS (SELECT date_diff('day', lag(d) OVER (PARTITION BY c ORDER BY d), d) gap FROM l) "
                    "SELECT gap FROM g WHERE gap IS NOT NULL").fetchall()
                gaps = [int(r[0]) for r in rows if r[0] is not None and int(r[0]) >= MIN_GAP_DAYS]
                source = "warehouse orders_enriched"
        except Exception:
            pass
        finally:
            try:
                con.close()
            except Exception:
                pass
    if not source:
        path = Path(root) / "inputs" / "order_lines.csv"
        if path.is_file():
            source = "inputs/order_lines.csv"
            seen: dict[str, set] = {}
            try:
                with path.open(encoding="utf-8", newline="") as fh:
                    for r in csv.DictReader(fh):
                        cust = str(r.get("customer_id") or r.get("customer_key") or "").strip()
                        try:
                            d = date.fromisoformat(str(r.get("order_ts") or r.get("order_date") or "")[:10])
                        except ValueError:
                            continue
                        if cust:
                            seen.setdefault(cust, set()).add(d)
            except (OSError, csv.Error):
                seen = {}
            for ds in seen.values():
                ds = sorted(ds)
                gaps += [(b - a).days for a, b in zip(ds, ds[1:]) if (b - a).days >= MIN_GAP_DAYS]
    if len(gaps) >= MIN_REPEAT_GAPS:
        return {"order_gap_days": int(statistics.median(gaps)), "order_gap_source": "orders", "repeat_gaps": len(gaps),
                "basis": f"median of {len(gaps)} gaps between a customer's orders ({source})"}
    return {"order_gap_days": None, "order_gap_source": "blueprint default", "repeat_gaps": len(gaps),
            "basis": (f"only {len(gaps)} repeat orders in {source}, so the default is used" if source
                      else "no order lines with customer ids, so the default is used")}


def _review_delay_days(category_key: str) -> tuple[int | None, str]:
    """Days after delivery to ask for a review for this category, from benchmarks.json (review_ask_<category>)."""
    items = {str(it.get("key")): it for it in _knowledge_optional("benchmarks").get("items") or [] if isinstance(it, dict)}
    it = items.get(f"review_ask_{category_key}") if category_key else None
    if not it:
        return None, ""
    low = _bench_low(it.get("value"))
    return (int(low), str(it.get("card") or "")) if low else (None, "")


def _timed_delay(flow_key: str, index: int, rep: dict, gap: dict, cat_key: str) -> tuple[float, str] | None:
    """The first step's wait from the brand's own data, where the blueprint's delay is only a default."""
    if index != 1:
        return None
    if flow_key == "replenishment" and (rep or {}).get("replenishment_source") == "orders":
        hours = max(24.0, (rep["replenishment_days"] - 5) * 24.0)
        return hours, f"The first reminder goes {int(hours // 24)} days after the order: {rep['basis']}, minus 5 days."
    if flow_key == "winback" and (gap or {}).get("order_gap_source") == "orders":
        hours = float(gap["order_gap_days"] * 2 * 24)
        return hours, (f"The winback starts {int(hours // 24)} days after the last order, twice the brand's "
                       f"{gap['order_gap_days']} day gap between orders ({gap['basis']}).")
    if flow_key == "review_request":
        days, card = _review_delay_days(cat_key)
        if days:
            return float(days * 24), (f"The review ask waits {days} days after delivery, the time {cat_key} products "
                                      f"need to show a result" + (f" (card {card})." if card else "."))
    return None


def _trigger_segment(trigger) -> dict | None:
    """For a segment trigger, the segment's name, definition and Klaviyo conditions from segments.json."""
    if not isinstance(trigger, dict) or trigger.get("type") != "segment" or not trigger.get("segment"):
        return None
    key = str(trigger["segment"])
    seg = next((s for s in _knowledge_optional("segments").get("segments") or []
                if isinstance(s, dict) and s.get("key") == key), None) or {}
    return {"key": key, "name": _clean(seg.get("name") or key.replace("_", " ")),
            "definition": _clean(seg.get("definition") or ""),
            "klaviyo_conditions": [_clean(c) for c in seg.get("klaviyo_conditions") or []]}


def _snapshot(root: Path, platform: str = "klaviyo") -> dict:
    snap = _read_json(_desk(root) / "platform" / f"{platform}_snapshot.json", {})
    return snap if isinstance(snap, dict) else {}


_FLOW_NAME_HINTS = (
    ("abandoned_checkout", r"checkout"), ("abandoned_cart", r"cart"), ("browse_abandon", r"browse|viewed product"),
    ("post_purchase_education", r"post.?purchase|thank you|order confirm|after purchase|onboard"),
    ("review_request", r"review"), ("replenishment", r"replenish|reorder|refill|restock"),
    ("winback", r"win.?back|lapsed|we miss"), ("vip", r"\bvip\b|loyal"), ("sunset", r"sunset|unengaged|re.?engag"),
    ("welcome", r"welcome|new subscriber|signup|sign.?up"),
)


def _flow_key_for_name(name: str) -> str | None:
    n = str(name or "").lower()
    for key, pat in _FLOW_NAME_HINTS:
        if re.search(pat, n):
            return key
    return None


def _category_key(category: str) -> str:
    c = str(category or "").lower()
    for key, pat in (("jewelry", r"jewel|gold|silver|diamond|ring|earring"), ("baby", r"baby|child|kid|infant|toddler"),
                     ("beauty", r"beauty|skin|cosmetic|hair|makeup"), ("supplements", r"supplement|vitamin|protein|nutrition"),
                     ("fashion", r"fashion|apparel|cloth|shoe|wear"), ("food", r"food|snack|coffee|tea|beverage"),
                     ("pet", r"\bpet|dog|cat\b"), ("fitness", r"fitness|gym|yoga|sport"),
                     ("home", r"home|kitchen|decor|furniture|bedding")):
        if re.search(pat, c):
            return key
    return ""


def _saved(root: Path, folder: str) -> list[dict]:
    d = _desk(root) / folder
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        data = _read_json(p, None)
        if isinstance(data, dict):
            out.append(data)
    return out


def plan_flows(root: Path) -> dict:
    """The flows this brand needs at its stage, in build order, each marked live, draft or missing."""
    root = Path(root)
    bp = _blueprints()
    kit_bb = _read_json(root / "brand_brain.json", {})
    currency = str(((kit_bb or {}).get("identity") or {}).get("currency") or "").upper()
    nums = _monthly_numbers(root)
    stage, basis = _stage_from(nums, currency)
    keys = _stage_flow_keys(bp, stage)
    snap = _snapshot(root)
    on_platform: dict[str, dict] = {}
    for fl in snap.get("flows") or []:
        k = _flow_key_for_name(fl.get("name"))
        if k and (k not in on_platform or str(fl.get("status") or "").lower() == "live"):
            on_platform[k] = fl
    saved = {}
    for fl in _saved(root, "flows"):
        if fl.get("flow_key"):
            saved.setdefault(fl["flow_key"], fl)
    category = _clean(((kit_bb or {}).get("identity") or {}).get("category") or
                      brand_brain.parse_brand_guidelines(root).get("category") or "")
    cat_key = _category_key(category)
    rep = _replenishment(root)
    gap = _order_gap(root)
    flows = []
    all_keys = keys + [k for k in sorted(bp["flows"], key=lambda x: (bp["flows"][x].get("build_order") or 99, x))
                       if k not in keys]
    for k in all_keys:
        f = bp["flows"][k]
        plat = on_platform.get(k)
        here = saved.get(k)
        if plat and str(plat.get("status") or "").lower() == "live":
            status, where = "live", "platform"
        elif plat:
            status, where = "draft", "platform"
        elif here:
            status, where = "draft", "here"
        else:
            status, where = "missing", None
        steps = [dict(s) for s in f.get("steps") or [] if isinstance(s, dict)]
        timed = _timed_delay(k, 1, rep, gap, cat_key) if steps else None
        if timed:
            steps[0]["delay_hours"] = timed[0]
            steps[0]["timing_note"] = timed[1]
        flows.append({
            "key": k, "flow_key": k, "name": f.get("name") or k, "build_order": f.get("build_order"),
            "tier": f.get("tier"), "min_stage": f.get("min_stage"), "in_stage": k in keys, "recommended": k in keys,
            "status": status, "where": where,
            "platform_flow": {"id": plat.get("id"), "name": plat.get("name"), "status": plat.get("status")} if plat else None,
            "saved_flow_id": (here or {}).get("id"), "goal": f.get("goal"), "kpi": f.get("kpi"),
            "trigger": f.get("trigger"), "trigger_segment": _trigger_segment(f.get("trigger")),
            "filters": f.get("filters") or [],
            "exit_conditions": f.get("exit_conditions") or [], "steps": steps, "step_count": len(steps),
            "channels": sorted({s.get("channel") for s in steps if s.get("channel")}),
            "category_notes": f.get("category_notes") or {},
            "category_note": (f.get("category_notes") or {}).get(cat_key, "") if cat_key else "",
            "cards": f.get("cards") or [],
        })
    later = [k for k in all_keys if k not in keys]
    now_flows = [x for x in flows if x["in_stage"]]
    return _clean_obj({
        "stage": stage, "stage_basis": basis, "numbers": nums,
        "thresholds": {"orders_a_month": list(STAGE_ORDER_LINES),
                       "revenue_a_month": list(STAGE_REVENUE_LINES.get(currency, ())) or None, "currency": currency},
        "category": cat_key, "category_label": category, "category_key": cat_key, "flows": flows,
        "coverage": {"live": sum(1 for x in now_flows if x["status"] == "live"),
                     "draft": sum(1 for x in now_flows if x["status"] == "draft"),
                     "missing": sum(1 for x in now_flows if x["status"] == "missing"), "total": len(now_flows)},
        "later": later,
        "replenishment_days": rep.get("replenishment_days"), "replenishment_source": rep.get("replenishment_source"),
        "replenishment": rep, "order_gap_days": gap.get("order_gap_days"), "order_gap": gap,
        "platform_snapshot": {"pulled_at": snap.get("pulled_at"), "source": snap.get("source")} if snap else None,
    })


# ------------------------------------------------------------------ flows

def _flow_context(blue: dict, channels: list[str]) -> str:
    """One line per step, so each step's writer knows the others and does not repeat them."""
    parts = []
    for i, st in enumerate(blue.get("steps") or [], 1):
        ch = str(st.get("channel") or "email")
        if ch in channels:
            parts.append(f"step {i} ({ch}, after {int(float(st.get('delay_hours') or 0))}h): {_clean(st.get('goal') or '')}")
    return f"{blue.get('name') or ''}: " + "; ".join(parts)


def generate_flow(root: Path, payload: dict, by: str = "owner", *, writer=None, checker=None) -> dict:
    """Create a flow from its blueprint and generate every step's message (email, SMS, WhatsApp or push)."""
    root = Path(root)
    payload = dict(payload or {})
    flow_key = str(payload.get("flow_key") or "").strip()
    bp = _blueprints()
    if flow_key not in bp["flows"]:
        raise ValueError(f"Unknown flow '{flow_key}'. Pick one of: {', '.join(sorted(bp['flows']))}.")
    blue = bp["flows"][flow_key]
    channels = [str(c).lower() for c in (payload.get("channels") or CHANNELS)]
    bad = [c for c in channels if c not in CHANNELS]
    if bad:
        raise ValueError("channels may be email, sms, whatsapp or push")
    kit = get_brand_kit(root)
    grounding = _grounding(root, kit)
    rep = _replenishment(root) if flow_key == "replenishment" else {}
    gap = _order_gap(root) if flow_key == "winback" else {}
    nums_stage = None
    try:
        plan = {"stage": _stage_from(_monthly_numbers(root), kit.get("currency") or "")[0]}
        nums_stage = plan["stage"]
    except Exception:
        nums_stage = None
    category = _clean(payload.get("category") or kit.get("category") or "")
    cat_key = _category_key(category) or (category if category in (blue.get("category_notes") or {}) else "")
    offer = payload.get("offer")
    notes: list[str] = []
    flow_id = _new_id("fl")
    steps_out: list[dict] = []
    cum = 0.0
    ctx = _flow_context(blue, channels)
    jobs: dict[int, object] = {}
    # Write every step at the same time (each is one AI call plus its Brand Brain check), then save them in order.
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=4)
    for i, st in enumerate(blue.get("steps") or [], 1):
        ch = str(st.get("channel") or "email")
        fw_key = str(st.get("framework") or "")
        if ch not in channels or (fw_key == "last_chance" and not offer):
            continue
        if fw_key == "incentive_reminder" and not offer:
            fw_key = "winback_checkin" if flow_key == "winback" else "gentle_reminder"
        sp = {"purpose": "flow", "flow_key": flow_key, "step": i, "framework": fw_key, "flow_context": ctx,
              "step_goal": st.get("goal"), "brief": payload.get("brief"),
              "offer": offer if fw_key in ("incentive_reminder", "last_chance", "welcome_offer") else None}
        if ch == "email":
            rec = _recipes()["recipes"]
            ep = {**sp, "recipe": st.get("recipe") if st.get("recipe") in rec else None,
                  "framework": fw_key if fw_key in _frameworks() else None}
            jobs[i] = pool.submit(_build_email, root, kit, grounding, ep, by, rep or None, writer=writer, checker=checker)
        else:
            jobs[i] = pool.submit(_build_message, root, kit, grounding, {**sp, "channel": ch}, by, rep or None,
                                  writer=writer, checker=checker)
    pool.shutdown(wait=True)
    for i, st in enumerate(blue.get("steps") or [], 1):
        ch = str(st.get("channel") or "email")
        if ch not in channels:
            notes.append(f"Step {i} ({ch}) was left out because {ch} is not one of the chosen channels.")
            continue
        fw_key = str(st.get("framework") or "")
        if fw_key == "last_chance" and not offer:
            notes.append(f"Step {i} was left out: it reminds people that an offer ends, and no offer with an end "
                         "date was given.")
            continue
        if fw_key == "incentive_reminder" and not offer:
            fw_key = "winback_checkin" if flow_key == "winback" else "gentle_reminder"
            notes.append(f"Step {i} uses a plain reminder, because no recovery offer was approved.")
        delay = float(st.get("delay_hours") or 0)
        timed = _timed_delay(flow_key, i, rep, gap, cat_key)
        if timed:
            delay = timed[0]
            notes.append(timed[1])
        elif i == 1 and flow_key in ("replenishment", "winback", "review_request") and st.get("condition"):
            notes.append(f"Step 1 waits the default {int(delay // 24)} days. {_sentence(st['condition'])}")
        built = jobs[i].result()   # raises here if that step failed, as before
        if ch == "email":
            email = built
            email["flow_id"] = flow_id
            email["step_goal"] = st.get("goal")
            email = _finish_email(root, email, grounding, cards=False)
            _save_email(root, email)
            ref = {"kind": "email", "id": email["id"]}
        else:
            msg = built
            msg["flow_id"] = flow_id
            msg["step_goal"] = st.get("goal")
            msg = _clean_obj(msg)
            _write_json(_desk(root) / "messages" / f"{msg['id']}.json", msg)
            ref = {"kind": ch, "id": msg["id"]}
        if (st.get("delay_from") or "previous") == "trigger":
            cum = max(cum, delay)
        else:
            cum += delay
        steps_out.append({"index": i, "delay_hours": delay, "delay_from": st.get("delay_from") or "previous",
                          "hours_from_trigger": cum, "channel": ch, "goal": st.get("goal"), "framework": fw_key,
                          "recipe": st.get("recipe"), "condition": st.get("condition"), "message_ref": ref})
    if cat_key and (blue.get("category_notes") or {}).get(cat_key):
        notes.append(f"For {cat_key} brands: {blue['category_notes'][cat_key]}")
    if blue.get("on_complete"):
        notes.append(str(blue["on_complete"]))
    trig_seg = _trigger_segment(blue.get("trigger"))
    if trig_seg:
        notes.append(f"This flow starts when someone joins the '{trig_seg['name']}' segment. Build that segment in "
                     "Klaviyo first (its conditions are listed with the trigger), then attach the flow to it.")
    now = _now_iso()
    flow = {
        "id": flow_id, "kind": "flow", "flow_key": flow_key, "name": blue.get("name") or flow_key,
        "trigger": blue.get("trigger"), "trigger_segment": trig_seg, "filters": blue.get("filters") or [],
        "exit_conditions": blue.get("exit_conditions") or [], "stage": nums_stage, "goal": blue.get("goal"),
        "kpi": blue.get("kpi"), "channels": channels, "category": category, "steps": steps_out,
        "cards": list(dict.fromkeys([*[str(c) for c in blue.get("cards") or []],
                                     *_cards(root, f"{flow_key.replace('_', ' ')} flow timing", 3)])),
        "notes": notes, "created_at": now, "updated_at": now, "by": str(by or "owner"),
    }
    flow = _clean_obj(flow)
    _write_json(_desk(root) / "flows" / f"{flow_id}.json", flow)
    return flow


# ------------------------------------------------------------------ calendar

def _segment_cap(seg: dict, stage: str) -> tuple[int, int, str]:
    fc = seg.get("frequency_cap")
    if isinstance(fc, dict) and fc.get("sends") is not None:
        return int(fc["sends"]), int(fc.get("per_days") or 7), "segments.json frequency_cap"
    if seg.get("max_per_week") is not None:
        return int(seg["max_per_week"]), 7, "segments.json max_per_week"
    use = f"{seg.get('use_for') or ''} {seg.get('definition') or ''}".lower()
    if re.search(r"exclude from (all|every)|suppress", use):
        return 0, 7, "segments.json use_for (excluded from campaigns)"
    if re.search(r"never the weekly calendar|occasional", use):
        return 1, 28, "segments.json use_for (occasional sends only)"
    if re.search(r"lower frequency cap|fewer, stronger", use):
        return 1, 7, "segments.json use_for (lower cap than engaged)"
    return DEFAULT_ENGAGED_CAP.get(stage, 2), 7, f"default cap for a {stage} brand"


def _occasions(root: Path, start: date, end: date) -> list[dict]:
    out: list[dict] = []
    con = _duck(root)
    if con is not None:
        try:
            if _has_table(con, "main", "sales_calendar"):
                for name, sd, ed, et, status in con.execute(
                        "SELECT event_name, start_date, end_date, event_type, status FROM main.sales_calendar "
                        "WHERE status <> 'rejected' AND event_type IN ('sale', 'festival', 'launch', 'other')").fetchall():
                    sd = sd if isinstance(sd, date) else date.fromisoformat(str(sd)[:10])
                    if start <= sd <= end:
                        out.append({"name": _clean(name), "date": sd.isoformat(), "type": et,
                                    "source": "warehouse sales_calendar", "status": status})
        except Exception:
            pass
        finally:
            try:
                con.close()
            except Exception:
                pass
    if not out:
        path = Path(root) / "inputs" / "sales_calendar.csv"
        if path.is_file():
            try:
                with path.open(encoding="utf-8", newline="") as fh:
                    for r in csv.DictReader(fh):
                        try:
                            sd = date.fromisoformat(str(r.get("start_date") or "")[:10])
                        except ValueError:
                            continue
                        if start <= sd <= end and str(r.get("status") or "").lower() != "rejected":
                            out.append({"name": _clean(r.get("event_name")), "date": sd.isoformat(),
                                        "type": r.get("event_type") or "", "source": "inputs/sales_calendar.csv"})
            except (OSError, csv.Error):
                pass
    return out


def build_calendar(root: Path, payload: dict) -> dict:
    """A dated campaign plan for N weeks. No segment ever gets more sends than its cap allows."""
    root = Path(root)
    payload = dict(payload or {})
    weeks = int(payload.get("weeks") or 4)
    if not 1 <= weeks <= 12:
        raise ValueError("weeks must be between 1 and 12")
    raw_start = payload.get("start")
    if raw_start:
        start = date.fromisoformat(str(raw_start)[:10])
    else:
        t = date.today()
        start = t + timedelta(days=(7 - t.weekday()) % 7 or 7)
    end = start + timedelta(days=7 * weeks - 1)
    seg_doc = _knowledge("segments")
    segs = {s["key"]: s for s in seg_doc.get("segments") or [] if isinstance(s, dict) and s.get("key")}
    kit_bb = _read_json(root / "brand_brain.json", {})
    currency = str(((kit_bb or {}).get("identity") or {}).get("currency") or "").upper()
    stage, _basis = _stage_from(_monthly_numbers(root), currency)
    stage = payload.get("stage") if payload.get("stage") in STAGES else stage
    caps: dict[str, dict] = {}
    for k, s in segs.items():
        sends, per, src = _segment_cap(s, stage)
        caps[k] = {"sends": sends, "per_days": per, "source": src, "name": s.get("name") or k}
    bench = _knowledge_optional("benchmarks").get("items") or []
    bench_cards = []
    sends_per_week = DEFAULT_SENDS_PER_WEEK[stage]
    for it in bench:
        if not isinstance(it, dict):
            continue
        key = str(it.get("key") or "").lower()
        if re.search(r"campaign.*(per_week|frequency)|sends_per_week", key) and it.get("stage") in (stage, None, "all"):
            try:
                sends_per_week = max(1, int(float(it.get("value"))))
                if it.get("card"):
                    bench_cards.append(str(it["card"]))
            except (TypeError, ValueError):
                pass
    if payload.get("sends_per_week"):
        sends_per_week = max(1, min(7, int(payload["sends_per_week"])))
    wanted = [str(x) for x in payload.get("segments") or [] if str(x) in segs]
    if not wanted:
        wanted = [k for k in segs if segs[k].get("group") == "engagement" and caps[k]["sends"] > 0][:2] or \
            [k for k in segs if caps[k]["sends"] > 0][:1]
    occasions = [{"name": _clean(o.get("name")), "date": str(o.get("date"))[:10], "source": "owner input"}
                 for o in payload.get("occasions") or [] if isinstance(o, dict) and o.get("name") and o.get("date")]
    occasions += _occasions(root, start, end)
    kit = get_brand_kit(root)
    angles = ["spotlight", "education"]
    if kit.get("proof"):
        angles.append("proof")
    angles.append("story")
    if kit.get("offers"):
        angles.append("offer")
    slot_days = {1: [1], 2: [1, 4], 3: [0, 2, 4], 4: [0, 1, 3, 5], 5: [0, 1, 2, 3, 4], 6: [0, 1, 2, 3, 4, 5],
                 7: list(range(7))}[sends_per_week]
    sent: dict[str, list[date]] = {k: [] for k in segs}
    campaigns: list[dict] = []
    dropped = 0
    occ_dates = {}
    for o in occasions:
        try:
            od = date.fromisoformat(o["date"])
        except ValueError:
            continue
        send = max(start, od - timedelta(days=2))
        occ_dates.setdefault(send, o)
    n = 0
    days = []
    for w in range(weeks):
        wk = start + timedelta(days=7 * w)
        for sd in slot_days:
            days.append(wk + timedelta(days=sd))
    for od in occ_dates:
        if od not in days and start <= od <= end:
            days.append(od)
    for d in sorted(days):
        occ = occ_dates.get(d)
        eligible = []
        for k in wanted:
            cap = caps[k]
            window = [x for x in sent[k] if (d - x).days < cap["per_days"]]
            if cap["sends"] > 0 and len(window) < cap["sends"]:
                eligible.append(k)
        if not eligible:
            dropped += 1
            continue
        angle = "occasion" if occ else angles[n % len(angles)]
        n += 1
        for k in eligible:
            sent[k].append(d)
        campaigns.append({"date": d.isoformat(), "weekday": d.strftime("%A"), "angle": angle,
                          "name": (f"{occ['name']}" if occ else {"spotlight": "Product spotlight",
                                                                 "education": "Using it well",
                                                                 "proof": "Customer proof", "story": "Brand story",
                                                                 "offer": "Offer reminder"}[angle]),
                          "occasion": occ["name"] if occ else "", "segments": eligible, "channel": "email",
                          "brief": {"purpose": "campaign", "occasion": occ["name"] if occ else "",
                                    "offer": kit["offers"][0]["id"] if angle == "offer" and kit.get("offers") else None,
                                    "recipe": "promo_hero" if angle in ("offer", "occasion") and kit.get("offers")
                                    else ("launch_hero" if angle == "spotlight" else "microtopic")}})
    # Final guard: a segment never goes over its cap in any window
    for k in wanted:
        cap = caps[k]
        ds = sorted(date.fromisoformat(c["date"]) for c in campaigns if k in c["segments"])
        for i, d in enumerate(ds):
            in_window = [x for x in ds[: i + 1] if (d - x).days < cap["per_days"]]
            if len(in_window) > cap["sends"]:
                raise AssertionError("calendar went over a segment cap")
    notes = []
    if dropped:
        notes.append(f"{dropped} planned send day(s) were skipped because every chosen segment was at its cap.")
    excluded = [k for k, c in caps.items() if c["sends"] == 0]
    if excluded:
        notes.append("Never send campaigns to: " + ", ".join(caps[k]["name"] for k in excluded) + ".")
    if not occasions:
        notes.append("No dated occasions were found in the brand files or the brief for these weeks.")
    items = [{"date": c["date"], "name": c["name"], "channel": c["channel"], "occasion": c["occasion"],
              "segment": ", ".join(caps[k]["name"] for k in c["segments"]), "segments": c["segments"],
              "angle": c["angle"]} for c in campaigns]

    def cap_line(k: str) -> str:
        c = caps[k]
        if c["sends"] == 0:
            return f"{c['name']}: no campaigns"
        per = "a week" if c["per_days"] == 7 else f"every {c['per_days']} days"
        return f"{c['name']}: {c['sends']} {per}"

    cal = {"weeks": weeks, "start": start.isoformat(), "end": end.isoformat(), "stage": stage,
           "sends_per_week": sends_per_week, "segments": wanted, "caps": [cap_line(k) for k in caps],
           "segment_caps": caps, "items": items, "campaigns": campaigns,
           "occasions": occasions, "sends_by_segment": {k: len(sent[k]) for k in wanted},
           "cards": list(dict.fromkeys([*bench_cards, *_cards(root, "campaign calendar frequency cap segments", 4)])),
           "notes": notes, "created_at": _now_iso()}
    cal = _clean_obj(cal)
    _write_json(_desk(root) / "calendar.json", cal)
    return cal


# ------------------------------------------------------------------ audit

class _DnsUnavailable(RuntimeError):
    pass


def _doh_resolver(name: str, rtype: str) -> list[str]:
    """DNS over HTTPS with a short timeout. Raises _DnsUnavailable when the lookup cannot be made."""
    url = "https://dns.google/resolve?" + urllib.parse.urlencode({"name": name, "type": rtype})
    req = urllib.request.Request(url, headers={"Accept": "application/dns-json", "User-Agent": "retention-audit/1"})
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        raise _DnsUnavailable(str(e)) from None
    if data.get("Status") not in (0, 3):
        raise _DnsUnavailable(f"status {data.get('Status')}")
    want = {"TXT": 16, "CNAME": 5, "MX": 15}.get(rtype.upper())
    return [str(a.get("data") or "").replace('" "', "").strip('"') for a in data.get("Answer") or []
            if want is None or a.get("type") == want]


DKIM_SELECTORS = ("kl", "kl2", "k1", "k2", "k3", "s1", "s2", "google", "selector1", "selector2", "default", "dkim",
                  "mail", "smtp", "zoho", "mandrill", "mxvault", "pm", "em", "sendgrid")


def _sending_domain(kit: dict, snap: dict) -> str:
    for k in ("sending_domain", "from_domain"):
        v = str((snap.get("account") or {}).get(k) or "").strip().lower()
        if v:
            return v
    fe = str((snap.get("account") or {}).get("from_email") or "")
    if "@" in fe:
        return fe.split("@", 1)[1].lower()
    h = _host(kit.get("store_url") or "")
    h = re.sub(r"^www\.", "", h)
    return "" if (not h or h.endswith("myshopify.com")) else h


def _dns_checks(domain: str, resolver) -> dict:
    res: dict[str, dict] = {}
    if not domain:
        for k in ("spf", "dkim", "dmarc"):
            res[k] = {"status": "unknown", "evidence": "No sending domain is known (the store runs on a platform "
                                                       "domain or none is set)."}
        return res
    try:
        txt = resolver(domain, "TXT") or []
        spf = [t for t in txt if "v=spf1" in t.lower()]
        res["spf"] = {"status": "pass" if spf else "fail",
                      "evidence": f"SPF record found on {domain}: {spf[0][:120]}" if spf else f"No SPF record on {domain}."}
        dm = resolver(f"_dmarc.{domain}", "TXT") or []
        dmarc = [t for t in dm if "v=dmarc1" in t.lower()]
        if dmarc:
            pol = (re.search(r"\bp=(\w+)", dmarc[0], re.I) or [None, "none"])[1].lower()
            res["dmarc"] = {"status": "pass", "evidence": f"DMARC policy p={pol} on _dmarc.{domain}." +
                            (" Fine for the Gmail and Yahoo sender rules; move to quarantine later." if pol == "none" else "")}
        else:
            res["dmarc"] = {"status": "fail", "evidence": f"No DMARC record at _dmarc.{domain}."}
        found = ""
        for host in (domain, f"send.{domain}"):
            for sel in DKIM_SELECTORS:
                name = f"{sel}._domainkey.{host}"
                ans = resolver(name, "TXT") or []
                if any("p=" in a or "dkim1" in a.lower() for a in ans):
                    found = name
                    break
                cn = resolver(name, "CNAME") or [] if sel in ("kl", "kl2", "s1", "s2", "selector1", "selector2") else []
                if cn:
                    found = f"{name} (CNAME to {cn[0][:60]})"
                    break
            if found or host != domain:
                break
        res["dkim"] = {"status": "pass" if found else "fail",
                       "evidence": f"DKIM key found at {found}." if found else
                       f"No DKIM key found under the {len(DKIM_SELECTORS)} common selectors on {domain}. If your "
                       "sender uses another selector, check it in your email platform's domain settings."}
    except _DnsUnavailable:
        for k in ("spf", "dkim", "dmarc"):
            res.setdefault(k, {"status": "unknown", "evidence": "The DNS lookup could not be made right now."})
    except Exception as e:
        for k in ("spf", "dkim", "dmarc"):
            res.setdefault(k, {"status": "unknown", "evidence": f"The DNS lookup failed: {str(e)[:80]}"})
    return res


def _rate_from_snapshot(snap: dict, field: str) -> float | None:
    rows = []
    for part in ("campaigns", "flows"):
        for w in ("last_30_days", "last_90_days", "csv_export"):
            rows = ((snap.get("reports") or {}).get(part) or {}).get(w) or []
            if rows:
                break
        vals = [(r.get(field), r.get("recipients") or 0) for r in rows if r.get(field) is not None]
        if vals:
            tot = sum(w for _, w in vals) or len(vals)
            return sum(float(v) * (w or 1) for v, w in vals) / tot
    return None


def _spam_rate(snap: dict) -> tuple[str, str]:
    if not snap:
        return "unknown", "Pull Klaviyo (or import a CSV export) to read the spam complaint rate."
    r = _rate_from_snapshot(snap, "spam_complaint_rate")
    if r is None:
        return "unknown", "No spam complaint rate in the Klaviyo reports yet."
    status = "fail" if r >= 0.003 else "pass"
    tail = " Under 0.1% is the safe target." if 0.001 <= r < 0.003 else ""
    return status, f"Spam complaint rate about {r * 100:.3f}%. Gmail and Yahoo require under 0.3%.{tail}"


def _api_check(chk: dict, snap: dict) -> tuple[str, str]:
    if not snap:
        return "unknown", "Pull Klaviyo (or import a CSV export) to check this."
    text = f"{chk.get('key')} {chk.get('label')}".lower()
    flows = snap.get("flows") or []
    live = {(_flow_key_for_name(f.get("name")) or ""): f for f in flows if str(f.get("status") or "").lower() == "live"}
    for key in FLOW_KEYS:
        words = key.replace("_", " ")
        pats = {"abandoned_checkout": r"checkout", "abandoned_cart": r"abandon\w* cart|cart abandon|\bcart\b",
                "browse_abandon": r"browse", "post_purchase_education": r"post.?purchase", "review_request": r"review",
                "winback": r"win.?back", "welcome": r"welcome", "sunset": r"sunset", "vip": r"\bvip\b",
                "replenishment": r"replenish"}
        if re.search(pats.get(key, words), text) and "flow" in text:
            if key in live:
                return "pass", f"'{live[key].get('name')}' is live in Klaviyo."
            return "fail", f"No live {words} flow in Klaviyo."
    if re.search(r"suppress|cleaned", text):
        return "unknown", ("Klaviyo suppresses hard bounces and spam complaints on its own, but the pull cannot see "
                           "the suppression list. Check it in Klaviyo under Profiles, Suppressed.")
    if re.search(r"(spam|complaint).*rate|rate.*(spam|complaint)", text):
        return _spam_rate(snap)
    if re.search(r"unsubscribe rate", text):
        r = _rate_from_snapshot(snap, "unsubscribe_rate")
        if r is None:
            return "unknown", "No unsubscribe rate in the reports yet."
        return ("pass" if r < 0.005 else "fail"), f"Unsubscribe rate about {r * 100:.2f}%."
    if re.search(r"unsubscribe", text):
        return "unknown", ("Klaviyo adds the one-click unsubscribe header itself when the unsubscribe tag is in the "
                           "email. Check that every live template has the {% unsubscribe %} link.")
    if re.search(r"placed order|conversion metric|integration", text):
        ok = bool((snap.get("metrics") or {}).get("placed_order_id"))
        return ("pass" if ok else "fail"), ("The store sends Placed Order to Klaviyo." if ok else
                                           "No Placed Order metric in Klaviyo. Connect the store integration.")
    if re.search(r"segment", text):
        segs = snap.get("segments") or []
        eng = [s for s in segs if re.search(r"engag|active|30|60|90", str(s.get("name") or ""), re.I)]
        if not segs:
            return "fail", "No segments in Klaviyo."
        return ("pass" if eng else "fail"), f"{len(segs)} segments; {len(eng)} look like engagement segments."
    if re.search(r"\blist", text):
        lists = snap.get("lists") or []
        return ("pass" if lists else "fail"), f"{len(lists)} lists in Klaviyo."
    if re.search(r"campaign", text):
        camps = snap.get("campaigns") or []
        recent = [c for c in camps if str(c.get("status") or "").lower() in ("sent", "scheduled")]
        return ("pass" if recent else "fail"), f"{len(recent)} sent or scheduled campaigns in the snapshot."
    return "unknown", "The snapshot does not show this setting. " + str(chk.get("fix") or "")


def _data_check(root: Path, chk: dict, kit: dict) -> tuple[str, str]:
    text = f"{chk.get('key')} {chk.get('label')}".lower()
    if re.search(r"spam|complaint", text):
        return _spam_rate(_snapshot(root))
    if re.search(r"bounce", text):
        snap = _snapshot(root)
        r = _rate_from_snapshot(snap, "bounce_rate") if snap else None
        if r is None:
            return "unknown", ("The Klaviyo pull has no bounce rate. Check it in Klaviyo under Analytics, "
                               "Deliverability (keep it under 1%).")
        return ("pass" if r < 0.01 else "fail"), f"Bounce rate about {r * 100:.2f}% (keep it under 1%)."
    if re.search(r"quiet hours|legal hours", text):
        sms = [m for m in _saved(root, "messages") if m.get("kind") == "sms"]
        if not sms:
            return "unknown", "No SMS built here yet. When you schedule texts, keep them inside the market's hours."
        rules, _src = _sms_rules(kit.get("jurisdiction") or "global")
        return "unknown", (f"{len(sms)} SMS drafts here. Sending time is set on the platform, so check it there: "
                           f"{_quiet_text(rules.get('quiet_hours'))}")
    if re.search(r"sunset", text):
        has = any(f.get("flow_key") == "sunset" for f in _saved(root, "flows"))
        snap_live = any(_flow_key_for_name(f.get("name")) == "sunset" for f in _snapshot(root).get("flows") or [])
        return ("pass" if has or snap_live else "fail"), ("A sunset flow exists." if has or snap_live else
                                                          "No sunset flow here or in Klaviyo.")
    if re.search(r"frequenc|cap|calendar", text):
        cal = _read_json(_desk(root) / "calendar.json", None)
        if isinstance(cal, dict) and (cal.get("segment_caps") or cal.get("caps")):
            return "pass", f"The campaign calendar from {str(cal.get('created_at'))[:10]} sets a cap for each segment."
        return "fail", "No campaign calendar with segment caps yet. Build one on the Retention screen."
    if re.search(r"address|footer", text):
        return ("pass", f"Address on file: {kit['address']}") if kit.get("address") else \
            ("unknown", "No address in the brand files; emails use Klaviyo's account address tag. Check it is set "
                        "in Klaviyo (Settings, Organization).")
    if re.search(r"unsubscribe", text):
        emails = _saved(root, "emails")
        if not emails:
            return "unknown", "No emails built here yet."
        bad = [e["id"] for e in emails if "{% unsubscribe" not in str(e.get("html") or "")]
        return ("pass" if not bad else "fail"), (f"All {len(emails)} saved emails carry the unsubscribe tag." if not bad
                                                 else f"{len(bad)} saved emails have no unsubscribe tag.")
    if re.search(r"order|repeat|replenish", text):
        rep = _replenishment(root)
        return ("pass" if rep.get("replenishment_source") == "orders" else "unknown"), rep.get("basis") or ""
    return "unknown", str(chk.get("fix") or chk.get("why") or "")


def run_audit(root: Path, *, dns_resolver=None) -> dict:
    """Score the brand's retention setup against audit_checklist.json, with evidence and ranked fixes."""
    root = Path(root)
    checklist = _knowledge("audit_checklist")
    checks = [c for c in checklist.get("checks") or [] if isinstance(c, dict) and c.get("key")]
    kit = get_brand_kit(root)
    snap = _snapshot(root)
    resolver = dns_resolver or _doh_resolver
    domain = _sending_domain(kit, snap)
    dns = None
    results = []
    for chk in checks:
        kind = str(chk.get("check") or "manual").lower()
        text = f"{chk.get('key')} {chk.get('label')}".lower()
        if kind == "dns":
            if dns is None:
                dns = _dns_checks(domain, resolver)
            which = "spf" if "spf" in text else ("dkim" if "dkim" in text else ("dmarc" if "dmarc" in text else ""))
            r = dns.get(which) or {"status": "unknown", "evidence": "This DNS check is not one this desk can read."}
            status, evidence = r["status"], r["evidence"]
        elif kind == "api":
            status, evidence = _api_check(chk, snap)
        elif kind == "data":
            status, evidence = _data_check(root, chk, kit)
        else:
            status, evidence = "unknown", "Check this by hand: " + str(chk.get("fix") or chk.get("why") or "")
        try:
            weight = float(chk.get("weight") or 1)
        except (TypeError, ValueError):
            weight = 1.0
        results.append({"key": chk["key"], "area": chk.get("area"), "label": chk.get("label"), "check": kind,
                        "status": status, "evidence": _clean(evidence), "why": chk.get("why"), "fix": chk.get("fix"),
                        "weight": weight})
    pw = sum(r["weight"] for r in results if r["status"] == "pass")
    fw = sum(r["weight"] for r in results if r["status"] == "fail")
    score = round(100 * pw / (pw + fw)) if (pw + fw) else 0
    ranked = sorted([r for r in results if r["status"] == "fail"], key=lambda r: (-r["weight"], r["key"]))
    to_check = sorted([r for r in results if r["status"] == "unknown"], key=lambda r: (-r["weight"], r["key"]))
    fixes = []
    for r in ranked + to_check:
        fixes.append({"key": r["key"], "label": r["label"], "area": r["area"], "status": r["status"],
                      "weight": r["weight"],
                      "fix": r["fix"], "evidence": r["evidence"],
                      "cards": _cards(root, f"{r['label']} {r['fix'] or ''}", limit=2, prefix="EM-")})
    out = {"score": score, "checked": sum(1 for r in results if r["status"] != "unknown"), "total": len(results),
           "passed": sum(1 for r in results if r["status"] == "pass"),
           "failed": len(ranked), "unknown": len(to_check), "sending_domain": domain,
           "klaviyo_snapshot": {"pulled_at": snap.get("pulled_at"), "source": snap.get("source")} if snap else None,
           "checks": results, "fixes": fixes, "ran_at": _now_iso(),
           "note": "The score counts only checks that could be read; unknown checks are listed with how to check them."}
    out = _clean_obj(out)
    _write_json(_desk(root) / "audit.json", out)
    return out


# ------------------------------------------------------------------ platforms (thin: messaging_platforms does the work)

def _platforms():
    try:
        from core.connect import messaging_platforms as mp
    except ImportError:
        raise ValueError("The messaging platforms connector (core/connect/messaging_platforms.py) is not installed "
                         "yet.") from None
    return mp


def _call_with_transport(fn, *args, transport=None, **kw):
    params = inspect.signature(fn).parameters
    if transport is not None and "transport" in params:
        kw["transport"] = transport
    return fn(*args, **kw)


def pull_platform(root: Path, platform: str, *, transport=None) -> dict:
    """Read-only pull from the platform into platform/<platform>_snapshot.json. Returns the summary."""
    root = Path(root)
    platform = str(platform or "klaviyo").lower()
    if platform not in PLATFORMS:
        raise ValueError(f"platform must be one of: {', '.join(PLATFORMS)}")
    mp = _platforms()
    if platform != "klaviyo":
        return {"platform": platform, "ok": False,
                "message": f"{platform.capitalize()} has nothing to pull here; templates are pushed for review only."}
    fn = getattr(mp, "pull_klaviyo", None) or getattr(mp, "pull_platform", None)
    try:
        res = _call_with_transport(fn, root, transport=transport)
    except Exception as e:
        raise ValueError(_scrub(str(e), root)) from None
    return _clean_obj(res)


def import_platform_csv(root: Path, platform: str, kind: str, csv_text: str) -> dict:
    root = Path(root)
    if str(platform or "klaviyo").lower() != "klaviyo":
        raise ValueError("Only Klaviyo CSV exports can be imported.")
    mp = _platforms()
    try:
        return _clean_obj(mp.import_klaviyo_csv(root, kind, csv_text))
    except ValueError as e:
        raise ValueError(_scrub(str(e), root)) from None


_OBJ_FOLDERS = {"email": "emails", "flow": "flows", "message": "messages", "sms": "messages", "whatsapp": "messages",
                "push": "messages"}


def _load_object(root: Path, object_type: str, object_id: str) -> dict:
    ot = str(object_type or "").lower()
    if ot not in _OBJ_FOLDERS:
        raise ValueError("object_type must be email, flow, message, sms, whatsapp or push")
    obj = _load(root, _OBJ_FOLDERS[ot], object_id)
    if ot in ("sms", "whatsapp", "push") and obj.get("kind") != ot:
        raise ValueError(f"That message is a {obj.get('kind')}, not a {ot}.")
    return obj


def _lint_problems(root: Path, obj: dict) -> list[str]:
    probs: list[str] = []
    if obj.get("kind") == "flow":
        for st in obj.get("steps") or []:
            ref = st.get("message_ref") or {}
            try:
                m = _load(root, "emails" if ref.get("kind") == "email" else "messages", str(ref.get("id")))
            except ValueError:
                probs.append(f"Step {st.get('index')} has no saved message.")
                continue
            n = len(((m.get("lint") or {}).get("errors")) or [])
            if n:
                probs.append(f"Step {st.get('index')} has {n} problem(s) to fix.")
        return probs
    n = len(((obj.get("lint") or {}).get("errors")) or [])
    if n:
        probs.append(f"This {obj.get('kind')} has {n} problem(s) the checks found.")
    return probs


def preview_push(root: Path, platform: str, object_type: str, object_id: str) -> dict:
    """Exactly what a push would send, which keys are missing, warnings, and why it is blocked if it is."""
    root = Path(root)
    platform = str(platform or "").lower()
    obj = _load_object(root, object_type, object_id)
    mp = _platforms()
    kit = get_brand_kit(root)
    res = mp.preview(root, platform, obj, kit)
    probs = _lint_problems(root, obj)
    res = dict(res)
    res["object_type"] = object_type
    res["object_id"] = object_id
    res["check_problems"] = probs
    if not res.get("blocked") and probs:
        res["blocked"] = "Fix the problems the checks found first: " + " ".join(probs)
    res["platform_writes"] = mp.writes_enabled(root)
    res["payloads"] = [{"key": c.get("key"), "method": c.get("method"), "path": c.get("path"), "body": c.get("json")}
                       for c in res.get("calls") or []]
    res["missing_keys"] = list(res.get("missing_keys") or [])
    res["warnings"] = list(res.get("warnings") or [])
    res["summary"] = (f"Blocked: {res['blocked']}" if res.get("blocked") else
                      f"{len(res['payloads'])} call(s) to {platform.capitalize()}. They create drafts or submit a "
                      "template for review. Nothing is sent to customers.")
    return _clean_obj(json.loads(_scrub(json.dumps(res, ensure_ascii=False, default=str), root)))


def _log_push(root: Path, rec: dict) -> None:
    path = _desk(root) / "push_log.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = _scrub(json.dumps(_clean_obj(rec), ensure_ascii=False, default=str), root)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def push_to_platform(root: Path, platform: str, object_type: str, object_id: str, *, by: str, confirm: bool,
                     transport=None) -> dict:
    """Create a draft (or submit a template for review) on the platform. Never sends. Needs confirm=True."""
    if confirm is not True:
        raise ValueError("Not pushed. Look at the preview first, then confirm. This creates a draft only; nothing is "
                         "sent to customers.")
    root = Path(root)
    platform = str(platform or "").lower()
    if platform not in PLATFORMS:
        raise ValueError(f"platform must be one of: {', '.join(PLATFORMS)}")
    obj = _load_object(root, object_type, object_id)
    mp = _platforms()
    pre = preview_push(root, platform, object_type, object_id)
    rec = {"at": _now_iso(), "by": str(by or "owner"), "platform": platform, "object_type": object_type,
           "object_id": object_id, "object_kind": obj.get("kind"), "payload_hash": pre.get("payload_hash"),
           "remote_ids": {}, "links": {}, "ok": False, "blocked": pre.get("blocked"), "error": None,
           "calls": len(pre.get("calls") or [])}
    if not mp.writes_enabled(root):   # checked here too, whatever the preview said
        rec["blocked"] = "Platform writes are off for this brand (retention.platform_writes)."
    if rec["blocked"]:
        _log_push(root, rec)
        return _clean_obj({**rec, "warnings": pre.get("warnings") or []})
    try:
        res = _call_with_transport(mp.push, root, platform, obj, brand_kit=get_brand_kit(root), transport=transport)
    except Exception as e:
        rec["error"] = _scrub(str(e), root)
        _log_push(root, rec)
        raise ValueError(rec["error"]) from None
    rec.update({"ok": bool(res.get("ok")), "remote_ids": res.get("remote_ids") or {}, "links": res.get("links") or {},
                "blocked": res.get("blocked"), "payload_hash": res.get("payload_hash") or rec["payload_hash"],
                "error": next((c.get("error") for c in res.get("calls") or [] if c.get("error")), None),
                "flow_spec_file": res.get("flow_spec_file")})
    _log_push(root, rec)
    out = {**rec, "warnings": res.get("warnings") or [], "call_results": res.get("calls") or []}
    return _clean_obj(json.loads(_scrub(json.dumps(out, ensure_ascii=False, default=str), root)))


def get_push_log(root: Path) -> list[dict]:
    path = _desk(Path(root)) / "push_log.jsonl"
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return list(reversed(out))


# ------------------------------------------------------------------ state

def _summary(obj: dict) -> dict:
    lint = obj.get("lint") or {}
    base = {"id": obj.get("id"), "kind": obj.get("kind"), "name": obj.get("name"), "purpose": obj.get("purpose"),
            "flow_key": obj.get("flow_key"), "step": obj.get("step"), "updated_at": obj.get("updated_at"),
            "errors": len(lint.get("errors") or []), "warnings": len(lint.get("warnings") or [])}
    if obj.get("kind") == "email":
        base["subject"] = obj.get("subject")
    if obj.get("kind") == "flow":
        base["steps"] = len(obj.get("steps") or [])
    return base


def _store_revenue(root: Path, days: int) -> float | None:
    """The store's own revenue over the last `days` days of order data (safe.orders_daily, else orders_enriched)."""
    con = _duck(root)
    if con is None:
        return None
    try:
        if _has_table(con, "safe", "orders_daily"):
            r = con.execute("SELECT sum(revenue) FROM safe.orders_daily WHERE date > (SELECT max(date) FROM "
                            f"safe.orders_daily) - INTERVAL {int(days)} DAY").fetchone()
            if r and r[0] is not None:
                return float(r[0])
        if _has_table(con, "main", "orders_enriched"):
            r = con.execute("SELECT sum(coalesce(net_revenue, price * quantity)) FROM main.orders_enriched WHERE "
                            "order_date > (SELECT max(order_date) FROM main.orders_enriched) - "
                            f"INTERVAL {int(days)} DAY").fetchone()
            if r and r[0] is not None:
                return float(r[0])
    except Exception:
        return None
    finally:
        try:
            con.close()
        except Exception:
            pass
    return None


def _bench_low(value) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", str(value or ""))
    return float(m.group(0)) if m else None


def _connections(root: Path) -> dict:
    """Per platform: has_key (all keys set, a yes or no), keys (which ones), last_pulled and a count summary."""
    try:
        raw = _platforms().platform_status(root)
    except Exception:
        flags = env_util.key_status(root, SECRET_KEYS)
        per = {"klaviyo": ("KLAVIYO_PRIVATE_API_KEY",), "whatsapp": ("WHATSAPP_TOKEN", "WHATSAPP_BUSINESS_ACCOUNT_ID"),
               "onesignal": ("ONESIGNAL_APP_ID", "ONESIGNAL_API_KEY")}
        raw = {p: {"has_key": {k: bool(flags.get(k)) for k in ks}} for p, ks in per.items()}
        raw["platform_writes"] = False
    out: dict = {"platform_writes": bool(raw.get("platform_writes"))}
    snap = _snapshot(root)
    for p in PLATFORMS:
        r = raw.get(p) or {}
        keys = r.get("has_key") if isinstance(r.get("has_key"), dict) else {}
        summary = None
        if p == "klaviyo" and snap:
            flows = snap.get("flows") or []
            summary = {"flows": len(flows),
                       "live_flows": sum(1 for f in flows if str(f.get("status") or "").lower() == "live"),
                       "campaigns": len(snap.get("campaigns") or []), "lists": len(snap.get("lists") or []),
                       "segments": len(snap.get("segments") or [])}
        out[p] = {"has_key": bool(keys) and all(keys.values()), "keys": keys, "ready": bool(r.get("ready")),
                  "last_pulled": r.get("last_pull") or (snap.get("pulled_at") if p == "klaviyo" and snap else None),
                  "source": r.get("last_pull_source") or (snap.get("source") if p == "klaviyo" and snap else None),
                  "summary": summary}
    return out


def get_state(root: Path) -> dict:
    """Connections, stage, flow coverage, last audit, email share, saved items, calendar and card count."""
    root = Path(root)
    conns = _connections(root)
    plan, plan_error = None, ""
    try:
        plan = plan_flows(root)
    except RetentionKnowledgeMissing as e:
        plan_error = str(e)
    audit = _read_json(_desk(root) / "audit.json", None)
    snap = _snapshot(root)
    attributed = (snap.get("email_attributed_revenue") or {}) if snap else {}
    days = {"last_30_days": 30, "last_90_days": 90}.get(str(attributed.get("window") or ""))
    store_rev = _store_revenue(root, days) if days else None
    share = None
    if attributed.get("value") is not None and store_rev:
        share = round(float(attributed["value"]) / store_rev, 4)
    bench = next((it for it in _knowledge_optional("benchmarks").get("items") or []
                  if isinstance(it, dict) and str(it.get("key")) == "email_share_of_store_revenue"), None) or \
        next((it for it in _knowledge_optional("benchmarks").get("items") or []
              if isinstance(it, dict) and re.search(r"email.*share.*store|owned.*revenue", str(it.get("key")))), None)
    low = _bench_low((bench or {}).get("value"))
    cur = str(((_read_json(root / "brand_brain.json", {}) or {}).get("identity") or {}).get("currency") or "")
    if share is not None:
        share_note = (f"Klaviyo credits {_money(float(attributed['value']), cur)} to email and SMS over the "
                      f"{str(attributed.get('window')).replace('_', ' ')}, against "
                      f"{_money(store_rev, cur)} of store revenue. Klaviyo's own number, so treat it as a ceiling.")
    elif attributed.get("value") is not None:
        share_note = ("Klaviyo's attributed revenue is in, but the store's revenue for the same dates is not, so "
                      "the share cannot be worked out yet.")
    else:
        share_note = "Pull Klaviyo or import a CSV to see how much revenue email and SMS bring in."
    emails = [_summary(e) for e in _saved(root, "emails")]
    flows = [_summary(f) for f in _saved(root, "flows")]
    messages = [_summary(m) for m in _saved(root, "messages")]
    for lst in (emails, flows, messages):
        lst.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    cal = _read_json(_desk(root) / "calendar.json", None)
    audit_out = None
    if isinstance(audit, dict):
        audit_out = {k: audit.get(k) for k in ("score", "checked", "total", "passed", "failed", "unknown", "ran_at",
                                               "sending_domain")}
        audit_out["fixes"] = [{k: f.get(k) for k in ("key", "label", "fix", "area", "status", "cards", "evidence")}
                              for f in audit.get("fixes") or []]
    return _clean_obj({
        "connections": conns,
        "platform_writes": conns.get("platform_writes"),
        "stage": (plan or {}).get("stage"), "stage_basis": (plan or {}).get("stage_basis"),
        "flow_coverage": [{k: f.get(k) for k in ("key", "flow_key", "name", "status", "where", "build_order",
                                                 "min_stage", "in_stage")} for f in (plan or {}).get("flows") or []],
        "coverage": (plan or {}).get("coverage"),
        "plan_error": plan_error,
        "audit": audit_out,
        "email_share": {"value": share, "benchmark": (low / 100.0) if low is not None else None,
                        "benchmark_text": f"{bench.get('value')} {bench.get('unit') or ''}".strip() if bench else "",
                        "card": (bench or {}).get("card"), "attributed_revenue": attributed.get("value"),
                        "window": attributed.get("window"), "store_revenue": store_rev, "note": share_note},
        "emails": emails, "flows": flows, "messages": messages,
        "calendar": cal if isinstance(cal, dict) else None,
        "options": _options(),
        "card_count": _card_count(),
        "knowledge": _knowledge_status(),
        "platform_snapshot": {"pulled_at": snap.get("pulled_at"), "source": snap.get("source")} if snap else None,
    })


__all__ = [
    "get_state", "get_brand_kit", "generate_email", "revise_email", "render_email_preview", "export_email",
    "lint_email", "plan_flows", "generate_flow", "generate_message", "lint_sms", "lint_whatsapp", "lint_push",
    "build_calendar", "run_audit", "pull_platform", "import_platform_csv", "preview_push", "push_to_platform",
    "get_push_log", "get_item", "revise_message", "export_message", "sms_stats", "RetentionKnowledgeMissing",
]
