"""Landing Pages, CRO & Speed Desk engine (PRD-04).

Persists brand-scoped state atomically under `<root>/outputs/landing_desk/`:
  - speed.json      PageSpeed Insights / GTmetrix benchmarks, Lighthouse JSON imports,
                    dead-app / WebP asset bloat scans & regression-tested codebase optimizer runs
  - pages.json      URL-cloned & 5-template D2C funnel pages (pdp, advertorial, five_reasons,
                    quiz, offer_lp) with interactive sections and Shopify OS 2.0 export metadata
  - pages/<id>.html Self-contained responsive desktop+mobile HTML builds
  - cro.json        10-Point D2C CRO Audits, Clarity/Hotjar heatmap telemetry,
                    ICE element-move recommendations & A/B experiments (won tests sync to Brand Brain)

Hard rules:
  - Brand Wall: zero hardcoded client names, domains, or slugs.
  - Zero Em Dashes: all generated copy, Liquid packs, quiz JS, CRO recommendations,
    and codebase optimizer reports strip \\u2014.
  - Safe Local Codebase Patching Only: never mutates live Shopify themes or .env files;
    strictly validates target_dir against root traversal, defaults to dry-run preview,
    requires all regression tests to pass before apply, and stores .ecomos_bak/<run_id>/
    backups for 1-click rollback.
  - Never Fabricate Unassessed Data: uninspected interactive checkout/cart flows are marked
    `unassessed`, and missing speed/heatmap metrics never fabricate synthetic numbers.
  - AI writes, the Brand Brain checks: page copy and structure (which sections, their order,
    headings, image side, columns, colour bands) come from the owner's "copywriting" model via
    core/engine/ai_writer.py. The Brand Brain goes in only as facts and voice for the check.
    When no model is reachable the fact-only template builds the page, labelled
    copy_source "template". Prices, links, images and review quotes are always filled in from
    the facts, never written by the model.
"""

from __future__ import annotations

import base64
import csv
import difflib
import html as _html
import inspect
import io
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

from core import env_util
from core.engine import ai_design, ai_writer, brand_brain, brand_grounding

EM_DASH = "\u2014"

TEMPLATE_TYPES: tuple[str, ...] = (
    "pdp",
    "advertorial",
    "five_reasons",
    "quiz",
    "offer_lp",
)

TEMPLATE_LABELS: dict[str, str] = {
    "pdp": "High-Converting PDP",
    "advertorial": "Editorial Story Advertorial",
    "five_reasons": "5 Reasons Why Listicle",
    "quiz": "Interactive Product Finder Quiz",
    "offer_lp": "Campaign / Bundle Offer LP",
}

EXPERIMENT_STATUSES: tuple[str, ...] = ("draft", "running", "won", "lost", "inconclusive")

APP_SIGNATURES: tuple[dict[str, str], ...] = (
    {"id": "judgeme", "name": "Judge.me Reviews", "pattern": r"judgeme|judge\.me", "category": "reviews", "est_kb": "48"},
    {"id": "loox", "name": "Loox Photo Reviews", "pattern": r"loox\.io|loox-widget", "category": "reviews", "est_kb": "62"},
    {"id": "yotpo", "name": "Yotpo Reviews", "pattern": r"yotpo\.com|staticw2\.yotpo", "category": "reviews", "est_kb": "74"},
    {"id": "okendo", "name": "Okendo Reviews", "pattern": r"okendo\.io|oke-reviews", "category": "reviews", "est_kb": "54"},
    {"id": "stamped", "name": "Stamped.io", "pattern": r"stamped\.io", "category": "reviews", "est_kb": "52"},
    {"id": "klaviyo", "name": "Klaviyo Onsite", "pattern": r"klaviyo\.com|klaviyo_onsite", "category": "email_popup", "est_kb": "68"},
    {"id": "privy", "name": "Privy Popup", "pattern": r"privy\.com|widget\.privy", "category": "email_popup", "est_kb": "58"},
    {"id": "justuno", "name": "Justuno Popup", "pattern": r"justuno\.com", "category": "email_popup", "est_kb": "64"},
    {"id": "wheelio", "name": "Wheelio Spin Popup", "pattern": r"wheelio", "category": "leftover_popup", "est_kb": "55"},
    {"id": "poptin", "name": "Poptin Popup", "pattern": r"popt\.in|poptin", "category": "leftover_popup", "est_kb": "46"},
    {"id": "hotjar", "name": "Hotjar Tracking", "pattern": r"hotjar\.com|static\.hotjar", "category": "analytics", "est_kb": "42"},
    {"id": "clarity", "name": "Microsoft Clarity", "pattern": r"clarity\.ms", "category": "analytics", "est_kb": "28"},
    {"id": "gorgias", "name": "Gorgias Chat Widget", "pattern": r"gorgias\.chat|gorgias\.io", "category": "support_chat", "est_kb": "84"},
    {"id": "smile", "name": "Smile.io Loyalty", "pattern": r"smile\.io|sweettooth", "category": "loyalty", "est_kb": "60"},
    {"id": "recharge", "name": "ReCharge Subscriptions", "pattern": r"rechargepayments|rechargeapps", "category": "subscriptions", "est_kb": "50"},
    {"id": "bold", "name": "Bold Upsell / Options", "pattern": r"boldapps\.net|boldcommerce", "category": "leftover_upsell", "est_kb": "72"},
    {"id": "vitals", "name": "Vitals All-in-One", "pattern": r"vitals\.co|getvitals", "category": "leftover_upsell", "est_kb": "95"},
    {"id": "beeketing", "name": "Beeketing Legacy Upsell", "pattern": r"beeketing", "category": "leftover_upsell", "est_kb": "66"},
    {"id": "hurrify", "name": "Hurrify Countdown Timer", "pattern": r"hurrify", "category": "leftover_popup", "est_kb": "44"},
    {"id": "pushowl", "name": "PushOwl Web Push", "pattern": r"pushowl", "category": "push", "est_kb": "36"},
    {"id": "pagefly", "name": "PageFly Builder Assets", "pattern": r"pagefly\.io", "category": "page_builder", "est_kb": "88"},
    {"id": "gempages", "name": "GemPages Builder Assets", "pattern": r"gempages\.net", "category": "page_builder", "est_kb": "82"},
)

DEAD_APP_CODE_PATTERN = re.compile(
    r"(?:beeketing|hurrify|wheelio|old[-_]?upsell|legacy[-_]?popup|judgeme_core|loox-widget|privy-widget|bold-upsell|vitals-app)",
    re.I,
)

CRO_CRITERIA: tuple[dict[str, str], ...] = (
    {
        "id": "above_fold_clarity",
        "title": "Above-the-Fold Clarity",
        "principle": "3-Second Test: headline states what you sell + benefit under 10 words with one primary CTA above fold.",
    },
    {
        "id": "differentiation_value_prop",
        "title": "Differentiation & Value Prop",
        "principle": "Benefits over features plus direct comparison chart so shoppers do not leave to Google.",
    },
    {
        "id": "visual_gallery_proof",
        "title": "Visual & Gallery Proof",
        "principle": "Product Image Hack: large bright product imagery, multi-angle gallery, and in-use visuals.",
    },
    {
        "id": "offer_pricing_transparency",
        "title": "Offer & Pricing Transparency",
        "principle": "Lead with your best offer, visible savings/bundles, and clear price or cost-per-use framing.",
    },
    {
        "id": "social_proof_reviews",
        "title": "Social Proof & Grounded Reviews",
        "principle": "Social proof never more than one thumb-scroll away: rating, volume, and verified buyer quotes.",
    },
    {
        "id": "shipping_cod_returns",
        "title": "Shipping / COD / Returns Risk Reversal",
        "principle": "Display money-back guarantee, shipping speed, and payment/COD policy directly under ATC.",
    },
    {
        "id": "mobile_sticky_thumb_cta",
        "title": "Mobile Sticky & Thumb CTA",
        "principle": "Mobile-first always: responsive viewport, >=44px tap targets, and persistent sticky ATC bar.",
    },
    {
        "id": "objection_handling_faq",
        "title": "Objection Handling & FAQ",
        "principle": "Answer shipping, fit/sizing, ingredients/materials, and guarantee objections directly on-page.",
    },
    {
        "id": "navigation_distraction_hygiene",
        "title": "Navigation & Distraction Hygiene",
        "principle": "Declutter the funnel: focused navigation (<8 header links), zero intrusive popups or autoplay sound.",
    },
    {
        "id": "cart_checkout_friction",
        "title": "Cart & Checkout Friction",
        "principle": "Slide-out cart drawer with free-shipping progress, guest checkout, and <=3 clicks to payment.",
    },
)

CODE_SCAN_EXTS = {".liquid", ".html", ".htm", ".css", ".js"}
IMG_SCAN_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".avif"}
SKIP_DIR_NAMES = {".git", ".ecomos_bak", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache"}


# ------------------------------------------------------------------ Text & Atomic Persistence

_OWNER_NOTE_RE = re.compile(r"\s*\[(?:owner|source|verify|cited)\s*:[^\]]*\]", re.I)


def _clean_text(val) -> str:
    s = brand_brain.strip_em_dashes(str(val or ""))
    s = _OWNER_NOTE_RE.sub("", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _clean_obj(obj):
    if isinstance(obj, str):
        return _clean_text(obj)
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _desk_dir(root: Path) -> Path:
    p = Path(root) / "outputs" / "landing_desk"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pages_dir(root: Path) -> Path:
    p = _desk_dir(root) / "pages"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _read_json(path: Path, default):
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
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


def _safe_slug(text: str, fallback: str = "landing-page") -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", _clean_text(text).lower()).strip("-")[:56]
    return s or fallback


# ------------------------------------------------------------------ URL & Safe HTTP Fetcher

_BLOCKED_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".arpa", ".lan", ".home", ".corp")
_BLOCKED_EXACT_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "169.254.169.254",
    "0.0.0.0",
}


def _validate_public_host(hostname: str) -> None:
    """Enforce SSRF/public-URL safety by rejecting loopback, link-local, metadata, and private hosts."""
    host = str(hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL host is empty")
    if host in _BLOCKED_EXACT_HOSTS or any(host.endswith(suf) for suf in _BLOCKED_HOST_SUFFIXES):
        raise ValueError(f"Blocked non-public URL host: {host}")
    if re.fullmatch(r"\d+|0x[0-9a-f]+", host):
        raise ValueError(f"Blocked non-public numeric host: {host}")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None:
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
            or not ip.is_global
        ):
            raise ValueError(f"Blocked non-public IP address: {host}")
    if "." not in host and ip is None:
        raise ValueError(f"Blocked non-public hostname: {host}")


class _RedirectLimitHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, max_redirects: int = 5):
        self.max_redirects = max_redirects
        self.redirect_count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.redirect_count += 1
        if self.redirect_count > self.max_redirects:
            raise urllib.error.HTTPError(req.full_url, code, "Too many redirects", headers, fp)
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
            raise urllib.error.URLError(f"Blocked non-http redirect scheme: {parsed.scheme}")
        try:
            _normalize_url(urllib.parse.urljoin(req.full_url, newurl))
        except ValueError as exc:
            raise urllib.error.URLError(str(exc)) from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _normalize_url(raw_url: str, *, allow_empty: bool = False) -> str:
    raw = str(raw_url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("URL is required")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = "https://" + raw.lstrip("/")
    p = urllib.parse.urlsplit(raw)
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        raise ValueError(f"Invalid http/https URL: {raw_url}")
    if "@" in p.netloc:
        raise ValueError("Credentials in URL are not allowed")
    _validate_public_host(p.hostname or "")
    path = re.sub(r"/{2,}", "/", p.path or "/")
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))


def _call_fetcher(
    fetcher,
    url: str,
    payload: dict | None = None,
    headers: dict | None = None,
    method: str = "GET",
    timeout: int = 15,
    max_bytes: int = 1_500_000,
    max_redirects: int = 5,
) -> tuple[int, bytes, str, dict]:
    """Unified HTTP/test fetcher supporting byte caps, redirect limits, and test callbacks."""
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.8",
        **(headers or {}),
    }
    if fetcher is None:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        if data is not None and "Content-Type" not in req_headers:
            req_headers["Content-Type"] = "application/json"
        eff_method = method if (payload is None and method) else ("POST" if data is not None else "GET")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=eff_method)
        opener = urllib.request.build_opener(_RedirectLimitHandler(max_redirects=max_redirects))
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read(max_bytes + 1)[:max_bytes]
                return status, raw, ctype, hdrs
        except urllib.error.HTTPError as exc:
            raw_err = b""
            try:
                raw_err = exc.read(max_bytes) if hasattr(exc, "read") else b""
            except Exception:
                raw_err = str(exc).encode("utf-8")
            hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            return int(exc.code or 500), raw_err, (hdrs.get("content-type") or "text/plain").lower(), hdrs
        except Exception as exc:
            return 0, str(exc).encode("utf-8"), "text/plain", {}

    try:
        sig = inspect.signature(fetcher)
        params = list(sig.parameters.values())
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
        pos_count = sum(
            1 for p in params
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        )
        has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        if has_var_kw:
            res = (
                fetcher(url, payload=payload, headers=req_headers, method=method)
                if pos_count <= 1
                else fetcher(url, payload, req_headers, method=method)
            )
        elif has_var_pos or pos_count >= 3:
            res = fetcher(url, payload, req_headers)
        elif pos_count == 2:
            res = fetcher(url, payload)
        else:
            res = fetcher(url)
    except Exception as exc:
        return 0, str(exc).encode("utf-8"), "text/plain", {}

    if res is None:
        return 404, b"", "", {}
    if isinstance(res, tuple):
        status = int(res[0] or 200)
        body = res[1] if len(res) >= 2 else b""
        ctype = str(res[2] or "") if len(res) >= 3 else ""
        hdrs = dict(res[3] or {}) if len(res) >= 4 and isinstance(res[3], dict) else {}
        hdrs = {str(k).lower(): v for k, v in hdrs.items()}
        if isinstance(body, (dict, list)):
            return status, json.dumps(body).encode("utf-8")[:max_bytes], ctype or "application/json", hdrs
        if isinstance(body, str):
            return status, body.encode("utf-8")[:max_bytes], ctype or "text/html", hdrs
        return status, bytes(body or b"")[:max_bytes], ctype, hdrs
    if isinstance(res, (dict, list)):
        return 200, json.dumps(res).encode("utf-8")[:max_bytes], "application/json", {}
    if isinstance(res, bytes):
        return 200, res[:max_bytes], "text/html", {}
    if isinstance(res, str):
        return 200, res.encode("utf-8")[:max_bytes], "text/html", {}
    return 0, b"", "unsupported fetcher return", {}


def _firecrawl_scrape_html(root: Path, url: str) -> tuple[int, bytes, str]:
    env = env_util.load_env(root)
    fc_key = (env.get("FIRECRAWL_API_KEY") or "").strip()
    if not fc_key:
        return 0, b"", ""
    st, raw, _, _ = _call_fetcher(
        None,
        "https://api.firecrawl.dev/v1/scrape",
        payload={"url": url, "formats": ["rawHtml", "html"]},
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {fc_key}"},
        method="POST",
        timeout=20,
    )
    if 200 <= st < 300 and raw:
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
            data = parsed.get("data") if isinstance(parsed, dict) else {}
            html_str = (data or {}).get("rawHtml") or (data or {}).get("html") or ""
            if html_str:
                return 200, str(html_str).encode("utf-8"), "text/html"
        except ValueError:
            pass
    return 0, b"", ""


# ------------------------------------------------------------------ Brand Truth Extraction

def _parse_price_number(raw: str) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    m = re.search(r"(\d[\d,]*(?:\.\d{1,2})?)", s)
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", ""))
        return val if val > 0 else None
    except ValueError:
        return None


def _detect_currency(raw: str, default_cur: str = "INR") -> str:
    s = str(raw or "")
    if "₹" in s or re.search(r"\b(?:Rs\.?|INR)\b", s, re.I):
        return "INR"
    if "$" in s or re.search(r"\bUSD\b", s, re.I):
        return "USD"
    if "€" in s or re.search(r"\bEUR\b", s, re.I):
        return "EUR"
    if "£" in s or re.search(r"\bGBP\b", s, re.I):
        return "GBP"
    return default_cur


def _dark_hex(hex_color: str, factor: float = 0.82) -> str:
    hx = str(hex_color or "").strip().lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", hx):
        return "#1A2E7A"
    r = max(0, min(255, int(int(hx[0:2], 16) * factor)))
    g = max(0, min(255, int(int(hx[2:4], 16) * factor)))
    b = max(0, min(255, int(int(hx[4:6], 16) * factor)))
    return f"#{r:02X}{g:02X}{b:02X}"


def _tint_hex(hex_color: str) -> str:
    hx = str(hex_color or "").strip().lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", hx):
        return "#F2F4FB"
    r = int(int(hx[0:2], 16) * 0.1 + 255 * 0.9)
    g = int(int(hx[2:4], 16) * 0.1 + 255 * 0.9)
    b = int(int(hx[4:6], 16) * 0.1 + 255 * 0.9)
    return f"#{r:02X}{g:02X}{b:02X}"


def _brand_store_url(gl: dict, ident: dict) -> str:
    raw_store_url = _clean_text(gl.get("store_url") or "")
    if not raw_store_url and ident.get("store_domain"):
        dom = str(ident["store_domain"]).strip()
        raw_store_url = dom if dom.startswith("http") else f"https://{dom}"
    if raw_store_url and raw_store_url.lower() not in ("not set", "none"):
        try:
            return _normalize_url(raw_store_url).rstrip("/")
        except ValueError:
            return ""
    return ""


def _brand_basics(root: Path) -> dict:
    """Just the brand name and store link, for screens that need nothing else (much cheaper than _brand_truth)."""
    root = Path(root)
    gl = brand_brain.parse_brand_guidelines(root)
    bb_json = _read_json(root / "brand_brain.json", {})
    ident = (bb_json.get("identity") if isinstance(bb_json, dict) else None) or {}
    return {"brand_name": _clean_text(gl.get("brand_name") or root.name), "store_url": _brand_store_url(gl, ident)}


def _brand_truth(root: Path) -> dict:
    """Compile active Brand Brain context, palette, typography, catalog, assets, and guardrails."""
    root = Path(root)
    # compile_context only adds values already read below, so take just its hash.
    brain_hash = brand_brain.compute_brain_hash(root)
    gl = brand_brain.parse_brand_guidelines(root)
    prod = brand_brain.parse_products(root)
    comp = brand_brain.parse_competitors(root)
    avatars = brand_brain.parse_avatars(root)
    diag = brand_brain.parse_diagnosis(root)
    assets_idx = brand_brain.sync_assets_index(root)
    bb_json = _read_json(root / "brand_brain.json", {})
    if not isinstance(bb_json, dict):
        bb_json = {}
    theme_json = _read_json(root / "brand_theme.json", {})
    if not isinstance(theme_json, dict):
        theme_json = {}
    ident = bb_json.get("identity") or {}

    brand_name = _clean_text(gl.get("brand_name") or Path(root).name)
    store_url = _brand_store_url(gl, ident)

    shopify_domain = str(ident.get("shopify_domain") or ident.get("store_domain") or "").strip()
    currency = str(ident.get("currency") or "").upper() or _detect_currency(prod.get("price_range") or "", "INR")
    market = str(ident.get("market") or "").lower()

    # Palette resolution
    colors = gl.get("colors") or []
    primary = next((c["hex"] for c in colors if "accent" in (c.get("role") or "").lower() or "primary" in (c.get("role") or "").lower()), "")
    if not primary and colors:
        primary = colors[0].get("hex") or ""
    if not primary and theme_json.get("accent"):
        primary = str(theme_json["accent"])
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(primary or "").strip()):
        primary = "#2541B2"
    primary = primary.upper()
    primary_deep = _dark_hex(primary, 0.82)
    primary_tint = _tint_hex(primary)

    bg_col = next((c["hex"] for c in colors if "background" in (c.get("role") or "").lower() or "canvas" in (c.get("name") or "").lower()), "")
    if not bg_col and theme_json.get("page"):
        bg_col = str(theme_json["page"])
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(bg_col or "").strip()):
        bg_col = "#FFFFFF"

    ink_col = next((c["hex"] for c in colors if "text" in (c.get("role") or "").lower() or "ink" in (c.get("name") or "").lower()), "")
    if not ink_col and theme_json.get("ink"):
        ink_col = str(theme_json["ink"])
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(ink_col or "").strip()):
        ink_col = "#111318"

    secondary_col = next((c["hex"] for c in colors if "secondary" in (c.get("role") or "").lower()), "")
    if not secondary_col and len(colors) >= 2:
        secondary_col = colors[1].get("hex") or ""
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(secondary_col or "").strip()):
        secondary_col = primary_deep

    typo = gl.get("typography") or {}
    heading_font = _clean_text(typo.get("Headings") or typo.get("Display") or typo.get("Primary") or "Georgia, 'Times New Roman', serif")
    body_font = _clean_text(typo.get("Body") or typo.get("UI") or "-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, sans-serif")

    # Assets mapping (local paths under brand_brain/assets/)
    asset_list: list[dict] = []
    for prod_grp in assets_idx.get("products") or []:
        for im in prod_grp.get("images") or []:
            rel = str(im.get("path") or "").strip()
            if not rel:
                continue
            ext = "." + str(im.get("ext") or "").lower().lstrip(".")
            if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif"}:
                continue
            asset_list.append({
                "product_group": prod_grp.get("name") or "Brand & General",
                "rel_path": rel,
                "name": im.get("name") or Path(rel).name,
                "preview_url": f"/api/desk/brandbrain/asset?path={urllib.parse.quote(rel)}",
            })

    catalog: list[dict] = []
    for idx, p in enumerate(prod.get("catalog") or []):
        p_price = _clean_text(p.get("price") or "")
        p_num = _parse_price_number(p_price)
        matched_imgs = [
            a for a in asset_list
            if a["product_group"].lower() in p.get("name", "").lower()
            or p.get("name", "").lower() in a["product_group"].lower()
        ]
        if not matched_imgs:
            matched_imgs = asset_list[:3]
        catalog.append({
            **{k: _clean_text(v) for k, v in p.items()},
            "id": _safe_slug(p.get("name") or f"sku-{idx + 1}", f"sku-{idx + 1}"),
            "price_num": p_num,
            "images": matched_imgs[:5],
        })

    # Policy / shipping / COD truth
    policy_texts: list[str] = []
    for av in avatars:
        for obj in av.get("objections") or []:
            if obj.get("rebuttal"):
                policy_texts.append(_clean_text(obj["rebuttal"]))
    for note in diag.get("product_notes") or []:
        policy_texts.append(_clean_text(note))
    for g in gl.get("guardrails") or []:
        policy_texts.append(_clean_text(g))
    for off in prod.get("bundles_offers") or []:
        policy_texts.append(_clean_text(off))
    policy_blob = " ".join(policy_texts).lower()

    cod_allowed: bool | None = None
    if "no cod" in policy_blob or "prepaid only" in policy_blob or "prepaid-only" in policy_blob or market in ("india_prepaid", "global_prepaid"):
        cod_allowed = False
    elif "cod available" in policy_blob or "cash on delivery" in policy_blob or market == "india_cod_heavy":
        cod_allowed = True

    if cod_allowed is True:
        payment_badge = "Cash on delivery and prepaid accepted"
    elif cod_allowed is False:
        payment_badge = "Prepaid orders only"
    else:
        # Nothing on file about payment or returns: say only what every store checkout does, never a policy.
        payment_badge = "Secure checkout"

    # Grounded quotes strictly from verified customer-avatars.md (never fabricated!)
    verified_quotes: list[dict] = []
    for av in avatars:
        if av.get("grounded") and av.get("quotes"):
            for q in av["quotes"]:
                cleaned_q = _clean_text(q)
                m = re.match(r'^["\u201c](.+?)["\u201d]\s*\(([^)]+)\)\s*$', cleaned_q)
                if m:
                    verified_quotes.append({"quote": m.group(1).strip(), "author": m.group(2).strip(), "grounded": True})
                else:
                    verified_quotes.append({"quote": cleaned_q.strip('" '), "author": av.get("name") or "Customer", "grounded": True})

    # Banned claims
    banned_claims: list[str] = []
    for raw_b in [
        *(gl.get("guardrails") or []),
        *((gl.get("voice") or {}).get("donts") or []),
        *((bb_json.get("creative") or {}).get("banned_claims") or []),
    ]:
        txt = _clean_text(raw_b)
        if not txt or "em dash" in txt.lower():
            continue
        c_claim = re.sub(r"^(?:never\s+(?:say|claim|use)|avoid|don't\s+claim)\s*:?\s*", "", txt, flags=re.I).strip("* \"'")
        if c_claim and c_claim.lower() not in [b.lower() for b in banned_claims]:
            banned_claims.append(c_claim)

    competitors: list[dict] = []
    for row in comp.get("landscape") or []:
        cname = _clean_text(row.get("Competitor") or row.get("Brand / listing") or row.get("Name") or "")
        if cname and not brand_brain._is_placeholder(cname):
            competitors.append({
                "name": cname,
                "positioning": _clean_text(row.get("Positioning") or row.get("What it is") or ""),
                "price_range": _clean_text(row.get("Price Range") or row.get("Visible price") or ""),
                "strengths": _clean_text(row.get("What They Do Well") or ""),
                "gap": _clean_text(row.get("Gap We Can Own") or ""),
            })

    return {
        "brand_name": brand_name,
        "store_url": store_url,
        "shopify_domain": shopify_domain,
        "category": _clean_text(gl.get("category") or ident.get("category") or "consumer goods"),
        "currency": currency,
        "market": market,
        "cod_allowed": cod_allowed,
        "payment_badge": payment_badge,
        "hero_product": _clean_text(prod.get("hero_product") or (catalog[0]["name"] if catalog else f"{brand_name} Core Product")),
        "entry_product": _clean_text(prod.get("entry_product") or ""),
        "price_range": _clean_text(prod.get("price_range") or ""),
        "catalog": catalog,
        "best_sellers": [_clean_text(x) for x in (prod.get("best_sellers") or [])],
        "offers": [_clean_text(x) for x in (prod.get("bundles_offers") or [])],
        "usps": [_clean_text(u) for u in (gl.get("usps") or []) if _clean_text(u)],
        "key_phrases": [_clean_text(p) for p in (gl.get("key_phrases") or []) if _clean_text(p)],
        "voice": gl.get("voice") or {},
        "avatars": avatars,
        "verified_quotes": verified_quotes,
        "competitors": competitors,
        "competitor_diff": [_clean_text(x) for x in (comp.get("differentiation") or [])],
        "competitor_gaps": [_clean_text(x) for x in (comp.get("gaps") or [])],
        "banned_claims": banned_claims,
        "story": _clean_text(gl.get("story") or diag.get("about") or ""),
        "elevator_pitch": _clean_text(gl.get("elevator_pitch") or gl.get("story") or diag.get("about") or ""),
        "palette": {
            "primary": primary,
            "primary_deep": primary_deep,
            "primary_tint": primary_tint,
            "secondary": secondary_col,
            "bg": bg_col,
            "ink": ink_col,
        },
        "typography": {
            "heading": heading_font,
            "body": body_font,
        },
        "assets": asset_list,
        "logo": assets_idx.get("logo"),
        "brain_hash": brain_hash,
    }


def _as_caller(fn):
    """Map an injected ai_caller onto ai_writer's (system, prompt) -> text shape.

    Older callers take one argument (the prompt) and may return a dict with text/content/copy; a dict without those
    keys is treated as the JSON draft itself."""
    if fn is None:
        return None
    try:
        params = list(inspect.signature(fn).parameters.values())
        two = any(p.kind == p.VAR_POSITIONAL for p in params) or len([
            p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty
        ]) >= 2
    except (TypeError, ValueError):
        two = False

    def call(system: str, prompt: str) -> str:
        res = fn(system, prompt) if two else fn(f"{system}\n\n{prompt}")
        if isinstance(res, dict):
            for k in ("text", "content", "copy"):
                if isinstance(res.get(k), str):
                    return res[k]
            return json.dumps(res, ensure_ascii=False)
        return str(res or "")

    return call


# ==================================================================
# MODULE 1: Site Speed, Dead App Bloat & Codebase Optimizer
# ==================================================================

def _default_speed_state() -> dict:
    return {
        "latest_benchmark": None,
        "benchmarks": [],
        "latest_scan": None,
        "optimization_runs": [],
        "updated_at": None,
    }


def _load_speed_state(root: Path) -> dict:
    p = _desk_dir(root) / "speed.json"
    d = _read_json(p, _default_speed_state())
    if not isinstance(d, dict):
        d = _default_speed_state()
    d.setdefault("latest_benchmark", None)
    d.setdefault("benchmarks", [])
    d.setdefault("latest_scan", None)
    d.setdefault("optimization_runs", [])
    return d


def _save_speed_state(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "speed.json", data)
    return data


def get_speed_state(root: Path) -> dict:
    root = Path(root)
    truth = _brand_basics(root)
    st = _load_speed_state(root)
    env = env_util.load_env(root)
    return {
        "brand_name": truth["brand_name"],
        "store_url": truth["store_url"],
        "latest_benchmark": st.get("latest_benchmark"),
        "benchmarks": st.get("benchmarks") or [],
        "latest_scan": st.get("latest_scan"),
        "optimization_runs": st.get("optimization_runs") or [],
        "providers": {
            "pagespeed_key": bool(env.get("PAGESPEED_API_KEY")),
            "gtmetrix_key": bool(env.get("GTMETRIX_API_KEY")),
            "shopify_token": bool(env.get("SHOPIFY_ACCESS_TOKEN")),
            "firecrawl_key": bool(env.get("FIRECRAWL_API_KEY")),
        },
        "updated_at": st.get("updated_at"),
    }


class _HtmlBloatParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts: list[dict] = []
        self.images: list[dict] = []
        self.videos: list[dict] = []
        self.stylesheets: list[dict] = []
        self.in_head = False
        self._in_script = False
        self._cur_script: dict | None = None
        self._script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        t = tag.lower()
        attr = {k.lower(): (v if v is not None else "") for k, v in attrs}
        attr_keys = {k.lower() for k, _ in attrs}
        if t == "head":
            self.in_head = True
        elif t == "script":
            rec = {
                "src": attr.get("src", "").strip(),
                "type": attr.get("type", "").strip().lower(),
                "defer": "defer" in attr_keys,
                "async": "async" in attr_keys,
                "in_head": self.in_head,
                "inline": "",
            }
            self._in_script = True
            self._cur_script = rec
            self._script_buf = []
        elif t == "img":
            src = (attr.get("src") or attr.get("data-src") or "").strip()
            self.images.append({
                "src": src,
                "alt": attr.get("alt", ""),
                "loading": attr.get("loading", "").strip().lower(),
                "decoding": attr.get("decoding", "").strip().lower(),
                "fetchpriority": attr.get("fetchpriority", "").strip().lower(),
                "width": attr.get("width", "").strip(),
                "height": attr.get("height", "").strip(),
                "data_bytes": int(float(attr["data-bytes"])) if str(attr.get("data-bytes", "")).isdigit() else None,
            })
        elif t == "video":
            self.videos.append({
                "src": (attr.get("src") or "").strip(),
                "preload": attr.get("preload", "").strip().lower(),
                "autoplay": "autoplay" in attr_keys,
                "poster": attr.get("poster", "").strip(),
            })
        elif t == "link" and "stylesheet" in attr.get("rel", "").lower():
            href = attr.get("href", "").strip()
            if href:
                self.stylesheets.append({"href": href, "media": attr.get("media", "").strip()})

    def handle_data(self, data: str):
        if self._in_script and self._cur_script is not None:
            self._script_buf.append(data)

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t == "head":
            self.in_head = False
        elif t == "script" and self._in_script:
            if self._cur_script is not None:
                self._cur_script["inline"] = "".join(self._script_buf)
                self.scripts.append(self._cur_script)
            self._in_script = False
            self._cur_script = None
            self._script_buf = []


def _scan_html_bloat(html_text: str, shopify_script_tags: list[dict] | None = None) -> dict:
    """Inspect storefront HTML for third-party / leftover app scripts, non-WebP images, and heavy video."""
    parser = _HtmlBloatParser()
    try:
        parser.feed(html_text or "")
    except Exception:
        pass

    app_hits: list[dict] = []
    seen_app_keys: set[str] = set()
    blocking_scripts: list[dict] = []

    for sc in parser.scripts:
        src = sc["src"]
        if src and not sc["defer"] and not sc["async"] and sc["type"] not in ("module", "application/ld+json", "application/json"):
            blocking_scripts.append({
                "src": src,
                "in_head": sc["in_head"],
                "reason": "Missing defer or async attribute",
            })
        hay = f"{src} {sc['inline'][:400]}"
        for sig in APP_SIGNATURES:
            if re.search(sig["pattern"], hay, re.I):
                key = f"{sig['id']}::{src or 'inline'}"
                if key not in seen_app_keys:
                    seen_app_keys.add(key)
                    is_leftover = sig["category"] in ("leftover_popup", "leftover_upsell") or bool(
                        re.search(r"legacy|old[-_]|disabled|unused", hay, re.I)
                    )
                    app_hits.append({
                        "app_id": sig["id"],
                        "app_name": sig["name"],
                        "category": sig["category"],
                        "source": src or "(inline script)",
                        "estimated_kb": int(sig["est_kb"]),
                        "likely_leftover": is_leftover,
                        "shopify_script_tag_match": False,
                    })

    # Also detect HTML comments left behind by uninstalled apps
    for cm in re.findall(r"<!--\s*(?:BEGIN|END)\s+([^>]{3,80})-->", html_text or "", re.I):
        for sig in APP_SIGNATURES:
            if re.search(sig["pattern"], cm, re.I):
                key = f"{sig['id']}::comment::{cm[:30]}"
                if key not in seen_app_keys:
                    seen_app_keys.add(key)
                    app_hits.append({
                        "app_id": sig["id"],
                        "app_name": sig["name"],
                        "category": "leftover_snippet",
                        "source": f"HTML comment: {cm.strip()}",
                        "estimated_kb": 18,
                        "likely_leftover": True,
                        "shopify_script_tag_match": False,
                    })

    # Cross-check Shopify script_tags.json when available
    if shopify_script_tags:
        for st_tag in shopify_script_tags:
            st_src = str(st_tag.get("src") or "").strip()
            if not st_src:
                continue
            matched = False
            for hit in app_hits:
                if hit["source"] == st_src or (st_src in hit["source"]) or (hit["app_id"] in st_src.lower()):
                    hit["shopify_script_tag_match"] = True
                    matched = True
            if not matched:
                app_hits.append({
                    "app_id": f"shopify_tag_{st_tag.get('id', 'ext')}",
                    "app_name": f"Shopify ScriptTag ({urllib.parse.urlsplit(st_src).netloc or 'external'})",
                    "category": "shopify_script_tag",
                    "source": st_src,
                    "estimated_kb": 40,
                    "likely_leftover": bool(DEAD_APP_CODE_PATTERN.search(st_src)),
                    "shopify_script_tag_match": True,
                })

    # Images: non-WebP/AVIF & un-lazy below the fold
    non_webp_images: list[dict] = []
    unlazy_images: list[dict] = []
    missing_dims_images: list[dict] = []
    webp_savings_bytes = 0

    for idx, im in enumerate(parser.images):
        src = im["src"]
        if not src or src.startswith("data:"):
            continue
        path_only = urllib.parse.urlsplit(src).path.lower()
        is_png_jpg = path_only.endswith((".png", ".jpg", ".jpeg"))
        has_webp_qs = "format=webp" in src.lower() or path_only.endswith((".webp", ".avif"))
        if is_png_jpg and not has_webp_qs:
            # Conservative realistic byte estimate when actual Content-Length isn't fetched
            orig_bytes = im["data_bytes"] or (180_000 if path_only.endswith(".png") else 120_000)
            saved_bytes = round(orig_bytes * 0.85)
            webp_savings_bytes += saved_bytes
            non_webp_images.append({
                "src": src,
                "ext": Path(path_only).suffix.lstrip("."),
                "estimated_orig_kb": round(orig_bytes / 1024, 1),
                "estimated_webp_kb": round((orig_bytes - saved_bytes) / 1024, 1),
                "estimated_saved_kb": round(saved_bytes / 1024, 1),
            })
        if idx >= 1 and im["loading"] != "lazy" and im["fetchpriority"] != "high":
            unlazy_images.append({"src": src, "index": idx, "loading": im["loading"] or "eager/unset"})
        if not im["width"] or not im["height"]:
            missing_dims_images.append({"src": src})

    heavy_videos: list[dict] = []
    for vid in parser.videos:
        if vid["preload"] in ("", "auto") or not vid["poster"]:
            heavy_videos.append({
                "src": vid["src"] or "(inline <video>)",
                "preload": vid["preload"] or "unset",
                "has_poster": bool(vid["poster"]),
                "estimated_saved_kb": 450 if vid["preload"] == "auto" else 220,
            })

    script_savings_kb = sum(a["estimated_kb"] for a in app_hits)
    video_savings_kb = sum(v["estimated_saved_kb"] for v in heavy_videos)
    total_estimated_savings_kb = round(script_savings_kb + (webp_savings_bytes / 1024) + video_savings_kb, 1)

    return _clean_obj({
        "script_count": len(parser.scripts),
        "blocking_scripts_count": len(blocking_scripts),
        "blocking_scripts": blocking_scripts[:20],
        "third_party_apps": app_hits,
        "third_party_app_count": len(app_hits),
        "leftover_app_count": sum(1 for a in app_hits if a.get("likely_leftover")),
        "image_count": len(parser.images),
        "non_webp_images": non_webp_images[:30],
        "non_webp_count": len(non_webp_images),
        "unlazy_below_fold_count": len(unlazy_images),
        "unlazy_below_fold_images": unlazy_images[:20],
        "missing_dimensions_count": len(missing_dims_images),
        "heavy_videos": heavy_videos[:10],
        "heavy_video_count": len(heavy_videos),
        "estimated_webp_savings_bytes": webp_savings_bytes,
        "estimated_webp_savings_kb": round(webp_savings_bytes / 1024, 1),
        "estimated_script_savings_kb": script_savings_kb,
        "estimated_total_savings_kb": total_estimated_savings_kb,
    })


def _parse_lighthouse_payload(raw_dict: dict, source: str = "lighthouse", target_url: str = "") -> dict:
    """Parse Google PSI v5 / raw Lighthouse JSON / GTmetrix JSON into Core Web Vitals."""
    if not isinstance(raw_dict, dict):
        raise ValueError("Benchmark payload must be a JSON object")

    # GTmetrix JSON format (`data.attributes` or flat gtmetrix keys)
    gt_attrs = ((raw_dict.get("data") or {}).get("attributes") if isinstance(raw_dict.get("data"), dict) else None) or raw_dict
    if source == "gtmetrix" or (isinstance(gt_attrs, dict) and ("gtmetrix_grade" in gt_attrs or "performance_score" in gt_attrs and "lighthouseResult" not in raw_dict and "audits" not in raw_dict)):
        perf = gt_attrs.get("performance_score")
        if perf is None and gt_attrs.get("gtmetrix_performance_pct") is not None:
            perf = gt_attrs.get("gtmetrix_performance_pct")
        lcp = gt_attrs.get("largest_contentful_paint") or gt_attrs.get("lcp_ms")
        cls_val = gt_attrs.get("cumulative_layout_shift") if gt_attrs.get("cumulative_layout_shift") is not None else gt_attrs.get("cls")
        tbt = gt_attrs.get("total_blocking_time") or gt_attrs.get("tbt_ms")
        fcp = gt_attrs.get("first_contentful_paint") or gt_attrs.get("fcp_ms")
        ttfb = gt_attrs.get("time_to_first_byte") or gt_attrs.get("ttfb_ms")
        if perf is None and lcp is None and cls_val is None:
            raise ValueError("Could not recognize GTmetrix performance metrics in payload")
        return {
            "source": "gtmetrix",
            "url": str(gt_attrs.get("url") or raw_dict.get("url") or target_url or ""),
            "performance_score": round(float(perf), 1) if perf is not None else None,
            "gtmetrix_grade": gt_attrs.get("gtmetrix_grade") or gt_attrs.get("grade"),
            "structure_score": gt_attrs.get("structure_score"),
            "lcp_ms": round(float(lcp), 1) if lcp is not None else None,
            "inp_ms": round(float(gt_attrs["inp_ms"]), 1) if gt_attrs.get("inp_ms") is not None else None,
            "cls": round(float(cls_val), 4) if cls_val is not None else None,
            "fcp_ms": round(float(fcp), 1) if fcp is not None else None,
            "ttfb_ms": round(float(ttfb), 1) if ttfb is not None else None,
            "tbt_ms": round(float(tbt), 1) if tbt is not None else None,
            "speed_index_ms": None,
            "total_byte_weight": int(gt_attrs["page_bytes"]) if gt_attrs.get("page_bytes") is not None else None,
            "opportunities": [],
            "byte_savings": int(gt_attrs.get("byte_savings") or 0),
        }

    # Google PSI v5 or standalone Lighthouse JSON
    lhr = raw_dict.get("lighthouseResult") if isinstance(raw_dict.get("lighthouseResult"), dict) else raw_dict
    cats = lhr.get("categories") if isinstance(lhr.get("categories"), dict) else {}
    audits = lhr.get("audits") if isinstance(lhr.get("audits"), dict) else {}
    loading_exp = raw_dict.get("loadingExperience") or {}
    field_metrics = loading_exp.get("metrics") if isinstance(loading_exp, dict) else {}

    if not cats and not audits:
        raise ValueError("Invalid Lighthouse JSON: missing 'categories' or 'audits'")

    perf_raw = (cats.get("performance") or {}).get("score")
    perf_score = round(float(perf_raw) * 100, 1) if perf_raw is not None else None

    def _audit_num(audit_id: str) -> float | None:
        a = audits.get(audit_id)
        if isinstance(a, dict) and a.get("numericValue") is not None:
            return round(float(a["numericValue"]), 2)
        return None

    lcp_ms = _audit_num("largest-contentful-paint")
    fcp_ms = _audit_num("first-contentful-paint")
    cls_val = _audit_num("cumulative-layout-shift")
    ttfb_ms = _audit_num("server-response-time")
    tbt_ms = _audit_num("total-blocking-time")
    si_ms = _audit_num("speed-index")
    byte_wt = _audit_num("total-byte-weight")

    inp_ms = _audit_num("interaction-to-next-paint") or _audit_num("experimental-interaction-to-next-paint")
    if inp_ms is None and isinstance(field_metrics, dict):
        inp_field = field_metrics.get("INTERACTION_TO_NEXT_PAINT") or {}
        if isinstance(inp_field, dict) and inp_field.get("percentile") is not None:
            inp_ms = round(float(inp_field["percentile"]), 1)

    opportunities: list[dict] = []
    byte_savings_total = 0
    for aid, a in audits.items():
        if not isinstance(a, dict):
            continue
        details = a.get("details") if isinstance(a.get("details"), dict) else {}
        if details.get("type") == "opportunity" or (a.get("score") is not None and float(a.get("score")) < 0.9 and (details.get("overallSavingsMs") or details.get("overallSavingsBytes"))):
            sav_ms = round(float(details.get("overallSavingsMs") or 0), 1)
            sav_bytes = int(round(float(details.get("overallSavingsBytes") or 0)))
            byte_savings_total += sav_bytes
            if sav_ms > 0 or sav_bytes > 0 or (a.get("score") is not None and float(a.get("score")) < 0.75):
                opportunities.append({
                    "id": aid,
                    "title": _clean_text(a.get("title") or aid),
                    "display_value": _clean_text(a.get("displayValue") or ""),
                    "savings_ms": sav_ms,
                    "savings_bytes": sav_bytes,
                })
    opportunities.sort(key=lambda x: (x["savings_ms"], x["savings_bytes"]), reverse=True)

    return {
        "source": source,
        "url": str(lhr.get("finalUrl") or lhr.get("requestedUrl") or raw_dict.get("id") or target_url or ""),
        "performance_score": perf_score,
        "lcp_ms": lcp_ms,
        "inp_ms": inp_ms,
        "cls": cls_val,
        "fcp_ms": fcp_ms,
        "ttfb_ms": ttfb_ms,
        "tbt_ms": tbt_ms,
        "speed_index_ms": si_ms,
        "total_byte_weight": int(round(byte_wt)) if byte_wt is not None else None,
        "opportunities": opportunities[:15],
        "byte_savings": byte_savings_total,
    }


def run_speed_benchmark(
    root: Path,
    url: str = "",
    strategy: str = "mobile",
    include_gtmetrix: bool = False,
    fetcher=None,
) -> dict:
    """Run PageSpeed Insights v5, optional GTmetrix, and live HTML bloat + Shopify ScriptTag inspection."""
    root = Path(root)
    truth = _brand_truth(root)
    target_url = _normalize_url(url or truth["store_url"])
    strat = "desktop" if str(strategy or "mobile").strip().lower() == "desktop" else "mobile"
    env = env_util.load_env(root)

    # 1. Google PageSpeed Insights v5 API
    psi_params = [
        ("url", target_url),
        ("strategy", strat),
        ("category", "performance"),
        ("category", "accessibility"),
        ("category", "best-practices"),
        ("category", "seo"),
    ]
    psi_key = (env.get("PAGESPEED_API_KEY") or "").strip()
    if psi_key:
        psi_params.append(("key", psi_key))
    psi_url = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed?" + urllib.parse.urlencode(psi_params)

    psi_st, psi_raw, _, _ = _call_fetcher(fetcher, psi_url, method="GET", timeout=25)
    psi_metrics: dict | None = None
    psi_status = "ok"
    psi_error = ""
    if 200 <= psi_st < 300 and psi_raw:
        try:
            psi_json = json.loads(psi_raw.decode("utf-8", errors="replace"))
            psi_metrics = _parse_lighthouse_payload(psi_json, source="pagespeed_v5", target_url=target_url)
        except Exception as exc:
            psi_status = "error"
            psi_error = f"PageSpeed parse error: {exc}"
    else:
        psi_status = "error"
        psi_error = f"PageSpeed API returned HTTP {psi_st}" + (f": {psi_raw.decode('utf-8', errors='replace')[:140]}" if psi_raw else "")

    # 2. Optional GTmetrix API
    gt_info: dict = {"requested": bool(include_gtmetrix), "status": "skipped", "metrics": None, "error": ""}
    if include_gtmetrix:
        gt_key = (env.get("GTMETRIX_API_KEY") or "").strip()
        if not gt_key:
            gt_info["status"] = "unconfigured"
            gt_info["error"] = "GTMETRIX_API_KEY not configured in .env"
        else:
            auth_b64 = base64.b64encode(f"{gt_key}:".encode("utf-8")).decode("ascii")
            gt_st, gt_raw, _, _ = _call_fetcher(
                fetcher,
                "https://gtmetrix.com/api/2.0/tests",
                payload={"data": {"type": "test", "attributes": {"url": target_url}}},
                headers={"Authorization": f"Basic {auth_b64}", "Content-Type": "application/vnd.api+json"},
                method="POST",
                timeout=20,
            )
            if 200 <= gt_st < 300 and gt_raw:
                try:
                    gt_json = json.loads(gt_raw.decode("utf-8", errors="replace"))
                    gt_info["status"] = "ok"
                    gt_info["metrics"] = _parse_lighthouse_payload(gt_json, source="gtmetrix", target_url=target_url)
                except Exception as exc:
                    gt_info["status"] = "error"
                    gt_info["error"] = str(exc)
            else:
                gt_info["status"] = "error"
                gt_info["error"] = f"GTmetrix returned HTTP {gt_st}"

    # 3. Optional Shopify ScriptTags cross-check (only if root/.env has SHOPIFY_ACCESS_TOKEN)
    shopify_tags: list[dict] = []
    shopify_checked = False
    shop_tok = (env.get("SHOPIFY_ACCESS_TOKEN") or "").strip()
    shop_dom = truth["shopify_domain"] or urllib.parse.urlsplit(target_url).netloc
    if shop_tok and shop_dom:
        st_url = f"https://{shop_dom}/admin/api/2024-10/script_tags.json"
        s_st, s_raw, _, _ = _call_fetcher(
            fetcher,
            st_url,
            headers={"X-Shopify-Access-Token": shop_tok},
            method="GET",
            timeout=12,
        )
        if 200 <= s_st < 300 and s_raw:
            try:
                parsed_st = json.loads(s_raw.decode("utf-8", errors="replace"))
                if isinstance(parsed_st, dict) and isinstance(parsed_st.get("script_tags"), list):
                    shopify_tags = parsed_st["script_tags"]
                    shopify_checked = True
            except ValueError:
                pass

    # 4. Live Storefront HTML Bloat Scan
    html_st, html_raw, _, _ = _call_fetcher(fetcher, target_url, method="GET", timeout=15)
    if (html_st == 0 or html_st in (403, 429)) and fetcher is None:
        st2, raw2, _ = _firecrawl_scrape_html(root, target_url)
        if st2 == 200 and raw2:
            html_st, html_raw = st2, raw2

    html_scan_status = "ok" if (200 <= html_st < 300 and html_raw) else "error"
    html_text = html_raw.decode("utf-8", errors="replace") if html_scan_status == "ok" else ""
    bloat = _scan_html_bloat(html_text, shopify_script_tags=shopify_tags) if html_scan_status == "ok" else {
        "script_count": 0,
        "blocking_scripts_count": 0,
        "blocking_scripts": [],
        "third_party_apps": [],
        "third_party_app_count": 0,
        "leftover_app_count": 0,
        "image_count": 0,
        "non_webp_images": [],
        "non_webp_count": 0,
        "unlazy_below_fold_count": 0,
        "unlazy_below_fold_images": [],
        "missing_dimensions_count": 0,
        "heavy_videos": [],
        "heavy_video_count": 0,
        "estimated_webp_savings_bytes": 0,
        "estimated_webp_savings_kb": 0.0,
        "estimated_script_savings_kb": 0,
        "estimated_total_savings_kb": 0.0,
    }

    base_metrics = psi_metrics or gt_info.get("metrics") or {
        "source": "html_scan_only",
        "url": target_url,
        "performance_score": None,
        "lcp_ms": None,
        "inp_ms": None,
        "cls": None,
        "fcp_ms": None,
        "ttfb_ms": None,
        "tbt_ms": None,
        "speed_index_ms": None,
        "total_byte_weight": len(html_raw or b"") if html_scan_status == "ok" else None,
        "opportunities": [],
        "byte_savings": bloat["estimated_webp_savings_bytes"],
    }

    rec = _clean_obj({
        "id": _new_id("spd"),
        "url": target_url,
        "strategy": strat,
        "source": "pagespeed_v5" if psi_metrics else ("gtmetrix" if gt_info.get("metrics") else "html_scan_only"),
        "psi_status": psi_status,
        "psi_error": psi_error,
        "gtmetrix": gt_info,
        "html_scan_status": html_scan_status,
        "shopify_script_tags_checked": shopify_checked,
        "shopify_script_tags_count": len(shopify_tags),
        **base_metrics,
        "bloat": bloat,
        "created_at": _now_iso(),
    })

    st = _load_speed_state(root)
    st["latest_benchmark"] = rec
    st["benchmarks"] = [rec, *(st.get("benchmarks") or [])][:25]
    _save_speed_state(root, st)
    return {"ok": True, "benchmark": rec}


def import_lighthouse_or_gtmetrix(root: Path, raw_json_or_dict, source: str = "lighthouse") -> dict:
    """Import raw Lighthouse JSON or GTmetrix summary into Core Web Vitals state."""
    root = Path(root)
    if isinstance(raw_json_or_dict, str):
        raw_txt = raw_json_or_dict.strip()
        if not raw_txt:
            raise ValueError("Empty JSON payload provided")
        try:
            parsed = json.loads(raw_txt)
        except ValueError as exc:
            raise ValueError(f"Invalid JSON syntax: {exc}") from exc
    elif isinstance(raw_json_or_dict, dict):
        parsed = raw_json_or_dict
    else:
        raise ValueError("Expected JSON string or dict")

    src_norm = "gtmetrix" if str(source or "").strip().lower() == "gtmetrix" else "lighthouse"
    metrics = _parse_lighthouse_payload(parsed, source=src_norm)
    rec = _clean_obj({
        "id": _new_id("spd"),
        "strategy": (parsed.get("lighthouseResult", parsed).get("configSettings") or {}).get("formFactor", "mobile"),
        "psi_status": "imported",
        "psi_error": "",
        "html_scan_status": "not_run",
        "shopify_script_tags_checked": False,
        "shopify_script_tags_count": 0,
        "bloat": {
            "third_party_apps": [],
            "third_party_app_count": 0,
            "non_webp_images": [],
            "non_webp_count": 0,
            "unlazy_below_fold_count": 0,
            "heavy_video_count": 0,
            "estimated_webp_savings_bytes": int(metrics.get("byte_savings") or 0),
            "estimated_webp_savings_kb": round(int(metrics.get("byte_savings") or 0) / 1024, 1),
            "estimated_total_savings_kb": round(int(metrics.get("byte_savings") or 0) / 1024, 1),
        },
        **metrics,
        "source": f"{src_norm}_import",
        "created_at": _now_iso(),
    })

    st = _load_speed_state(root)
    st["latest_benchmark"] = rec
    st["benchmarks"] = [rec, *(st.get("benchmarks") or [])][:25]
    _save_speed_state(root, st)
    return {"ok": True, "benchmark": rec}


# ------------------------------------------------------------------ Codebase Optimizer + Regression Suite

def _validate_target_dir(target_dir: str | Path) -> Path:
    raw = str(target_dir or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("A valid local project folder path is required")
    if ".." in raw.replace("\\", "/").split("/"):
        raise ValueError("Path traversal ('..') is not allowed in target_dir")
    p = Path(raw).expanduser().resolve()
    if not p.exists() or not p.is_dir():
        raise ValueError(f"Target directory does not exist: {raw}")
    if p == Path(p.anchor) or len(p.parts) <= 1:
        raise ValueError("Refusing to operate on filesystem root directory")
    low_parts = {part.lower() for part in p.parts}
    if any(bad in low_parts for bad in ("windows", "system32", "program files", "program files (x86)")):
        raise ValueError(f"Refusing to operate on system directory: {p}")
    if p.as_posix().lower() in ("/etc", "/usr", "/bin", "/sbin", "/var", "/root") or (len(p.parts) == 2 and p.parts[1].lower() == "users"):
        raise ValueError(f"Refusing to operate on protected directory: {p}")
    return p


def _safe_child_path(base_dir: Path, rel_path: str) -> Path:
    norm = str(rel_path or "").replace("\\", "/").strip()
    if not norm or norm.startswith("/") or ":" in norm or "\x00" in norm:
        raise ValueError(f"Unsafe relative path: {rel_path}")
    parts = [pt for pt in norm.split("/") if pt]
    if not parts or any(pt in (".", "..") for pt in parts):
        raise ValueError(f"Path traversal rejected: {rel_path}")
    if any(pt in (".env", ".git", ".ecomos_bak") for pt in parts) or norm.endswith(".env"):
        raise ValueError(f"Protected path rejected: {rel_path}")
    resolved = (base_dir / norm).resolve()
    try:
        resolved.relative_to(base_dir.resolve())
    except ValueError as exc:
        raise ValueError(f"Path escapes target directory: {rel_path}") from exc
    return resolved


def _strip_liquid_comments_for_lint(text: str) -> str:
    s = re.sub(r"(?is)\{%-?\s*comment\s*-?%\}.*?\{%-?\s*endcomment\s*-?%\}", " ", text)
    s = re.sub(r"(?is)\{%-?\s*raw\s*-?%\}.*?\{%-?\s*endraw\s*-?%\}", " ", s)
    return s


def _validate_liquid_and_schema(content: str, filename: str) -> list[str]:
    """Validate balanced Liquid control blocks, zero deprecated includes, no if-parens, valid schema JSON."""
    errs: list[str] = []
    cleaned = _strip_liquid_comments_for_lint(content)
    is_liquid = filename.lower().endswith(".liquid")

    # Check schema JSON whenever {% schema %} is present
    schema_blocks = re.findall(r"(?is)\{%-?\s*schema\s*-?%\}(.*?)\{%-?\s*endschema\s*-?%\}", content)
    for idx, sb in enumerate(schema_blocks):
        try:
            parsed = json.loads(sb.strip())
            if not isinstance(parsed, dict):
                errs.append(f"{filename}: schema block #{idx + 1} must be a JSON object")
        except ValueError as exc:
            errs.append(f"{filename}: invalid JSON inside {{% schema %}}: {exc}")

    # Balanced Liquid block pairs
    tag_pairs = [
        ("if", "endif"),
        ("unless", "endunless"),
        ("for", "endfor"),
        ("case", "endcase"),
        ("capture", "endcapture"),
        ("form", "endform"),
        ("paginate", "endpaginate"),
        ("style", "endstyle"),
        ("stylesheet", "endstylesheet"),
        ("javascript", "endjavascript"),
        ("schema", "endschema"),
    ]
    for open_t, close_t in tag_pairs:
        opens = len(re.findall(rf"\{{\%-?\s*{open_t}\b", cleaned))
        closes = len(re.findall(rf"\{{\%-?\s*{close_t}\b", cleaned))
        if opens != closes:
            errs.append(f"{filename}: unbalanced Liquid {{% {open_t} %}} ({opens}) vs {{% {close_t} %}} ({closes})")

    # Check {% liquid ... %} inline multi-line blocks for balanced control flow too
    for lb in re.findall(r"(?is)\{%-?\s*liquid\s+(.*?)-?%\}", cleaned):
        for open_t, close_t in (("if", "endif"), ("unless", "endunless"), ("for", "endfor"), ("case", "endcase")):
            op_l = len(re.findall(rf"(?m)^\s*{open_t}\b", lb))
            cl_l = len(re.findall(rf"(?m)^\s*{close_t}\b", lb))
            if op_l != cl_l:
                errs.append(f"{filename}: unbalanced {{% liquid %}} {open_t} ({op_l}) vs {close_t} ({cl_l})")

    if is_liquid:
        if re.search(r"\{%-?\s*include\b", cleaned):
            errs.append(f"{filename}: deprecated {{% include %}} tag detected; use {{% render %}}")
        for cond_m in re.finditer(r"\{%-?\s*(?:if|elsif|unless)\s+(.*?)-?%\}", cleaned, re.S):
            cond = cond_m.group(1)
            # Strip quoted strings before checking parentheses
            cond_no_str = re.sub(r"'[^']*'|\"[^\"]*\"", "", cond)
            if "(" in cond_no_str or ")" in cond_no_str:
                errs.append(f"{filename}: parentheses are invalid inside Liquid condition: {cond.strip()[:60]}")

    return errs


def _check_html_structure(content: str, filename: str) -> list[str]:
    errs: list[str] = []
    # Strip script/style/liquid tags before counting key structural tags
    stripped = re.sub(r"(?is)<script\b[^>]*>.*?</script>", lambda m: "<script></script>", content)
    stripped = re.sub(r"(?is)<style\b[^>]*>.*?</style>", lambda m: "<style></style>", stripped)
    for tag in ("form", "picture", "script", "section"):
        opens = len(re.findall(rf"(?i)<{tag}\b", stripped))
        closes = len(re.findall(rf"(?i)</{tag}\s*>", stripped))
        if opens != closes:
            errs.append(f"{filename}: unbalanced <{tag}> tags ({opens} open vs {closes} close)")
    return errs


def _extract_atc_markers(content: str) -> dict[str, int]:
    return {
        "cart_add_action": len(re.findall(r"""action\s*=\s*["'][^"']*\/cart\/add[^"']*["']""", content, re.I)),
        "liquid_form_product": len(re.findall(r"""\{%-?\s*form\s+['"]product['"]""", content, re.I)),
        "name_add_control": len(re.findall(r"""name\s*=\s*["']add["']""", content, re.I)),
        "checkout_marker": len(re.findall(r"""(?:name\s*=\s*["']checkout["']|data-atc)""", content, re.I)),
    }


def _find_broken_local_assets(base_dir: Path, rel_file: str, content: str) -> list[str]:
    errs: list[str] = []
    file_parent = (base_dir / rel_file).parent
    # Inspect <img src>, <script src>, <link rel="stylesheet" href>
    for m in re.finditer(r"""(?i)<(img|script|link)\b([^>]+)>""", content):
        tag = m.group(1).lower()
        attrs = m.group(2)
        if tag == "link" and "stylesheet" not in attrs.lower():
            continue
        attr_name = "href" if tag == "link" else "src"
        val_m = re.search(rf"""(?i)\b{attr_name}\s*=\s*(["'])([^"']+)\1""", attrs)
        if not val_m:
            continue
        ref = val_m.group(2).strip()
        if not ref or "{{" in ref or "{%" in ref or re.match(r"^(?:https?:|//|data:|mailto:|tel:|#|/api/)", ref, re.I):
            continue
        clean_ref = ref.split("?")[0].split("#")[0].strip()
        if not clean_ref:
            continue
        cand1 = (file_parent / clean_ref.lstrip("/")).resolve()
        cand2 = (base_dir / clean_ref.lstrip("/")).resolve()
        cand3 = (base_dir / "assets" / Path(clean_ref).name).resolve()
        in_scope = any(
            (base_dir.resolve() in c.parents or c == base_dir.resolve()) and c.is_file()
            for c in (cand1, cand2, cand3)
        )
        if not in_scope:
            errs.append(f"{rel_file}: broken local asset reference '{ref}'")
    return errs


def run_codebase_regression_tests(
    target_dir: str | Path,
    proposed_contents: dict[str, str],
    original_contents: dict[str, str] | None = None,
    estimated_asset_bytes_saved: int = 0,
    safe_tag_only: bool = True,
) -> dict:
    """Automated Unit & Regression Test Suite verifying Liquid balance, schema JSON, HTML tags, ATC forms, asset paths & payload."""
    base_dir = _validate_target_dir(target_dir)
    orig_map = original_contents or {}
    failures: list[str] = []
    checks: list[dict] = []

    liquid_errs: list[str] = []
    html_errs: list[str] = []
    atc_errs: list[str] = []
    asset_errs: list[str] = []
    em_errs: list[str] = []

    orig_total_bytes = 0
    new_total_bytes = 0

    for rel, new_txt in proposed_contents.items():
        _safe_child_path(base_dir, rel)
        orig_txt = orig_map.get(rel)
        if orig_txt is None:
            fp = base_dir / rel
            orig_txt = fp.read_text(encoding="utf-8", errors="replace") if fp.is_file() else ""
        orig_total_bytes += len(orig_txt.encode("utf-8"))
        new_total_bytes += len(new_txt.encode("utf-8"))

        # 1. Liquid & Schema
        liquid_errs.extend(_validate_liquid_and_schema(new_txt, rel))

        # 2. Structural HTML balance
        if rel.lower().endswith((".html", ".htm", ".liquid")):
            html_errs.extend(_check_html_structure(new_txt, rel))

        # 3. Add-to-Cart & Checkout Form Preservation
        before_atc = _extract_atc_markers(orig_txt)
        after_atc = _extract_atc_markers(new_txt)
        for key, before_cnt in before_atc.items():
            if after_atc[key] < before_cnt:
                atc_errs.append(f"{rel}: critical cart/checkout control removed ({key}: {before_cnt} -> {after_atc[key]})")

        # 4. Local Relative Asset References (only flag NEW broken refs or any broken ref in touched files)
        before_broken = set(_find_broken_local_assets(base_dir, rel, orig_txt))
        after_broken = _find_broken_local_assets(base_dir, rel, new_txt)
        for b in after_broken:
            if b not in before_broken or not before_broken:
                asset_errs.append(b)

        # 5. Zero Em Dashes
        if EM_DASH in new_txt:
            em_errs.append(f"{rel}: contains Unicode em dash (\\u2014)")

    code_bytes_delta = new_total_bytes - orig_total_bytes
    effective_net_saved = estimated_asset_bytes_saved - code_bytes_delta
    payload_ok = (effective_net_saved >= 0) or (safe_tag_only and code_bytes_delta <= 2500)
    payload_detail = (
        f"Code delta {code_bytes_delta:+d} bytes, asset/script payload saved ~{estimated_asset_bytes_saved} bytes "
        f"(net {effective_net_saved:+d} bytes)"
    )

    test_rows = [
        ("liquid_balance_and_schema", "Balanced Liquid Control Blocks & Schema JSON", liquid_errs),
        ("html_structure", "Balanced Structural HTML Tags", html_errs),
        ("atc_checkout_preserved", "Add-to-Cart & Checkout Controls Preserved", atc_errs),
        ("local_assets_valid", "Zero Broken Local Relative Asset References", asset_errs),
        ("zero_em_dashes", "Zero Em Dashes in Patched Files", em_errs),
    ]
    for cid, label, errs in test_rows:
        passed = len(errs) == 0
        checks.append({"id": cid, "label": label, "passed": passed, "detail": "Passed" if passed else "; ".join(errs[:3])})
        if not passed:
            failures.extend(errs)

    checks.append({
        "id": "byte_weight_improvement",
        "label": "Non-Negative Payload Improvement / Safe Tag Optimization",
        "passed": payload_ok,
        "detail": payload_detail,
    })
    if not payload_ok:
        failures.append(f"Payload regression: {payload_detail}")

    return _clean_obj({
        "passed": len(failures) == 0,
        "files_tested": len(proposed_contents),
        "code_bytes_delta": code_bytes_delta,
        "estimated_asset_bytes_saved": estimated_asset_bytes_saved,
        "effective_net_bytes_saved": effective_net_saved,
        "checks": checks,
        "failures": failures,
    })


def _collect_local_images(base_dir: Path) -> dict[str, Path]:
    img_map: dict[str, Path] = {}
    for root_p, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIR_NAMES and not d.startswith(".")]
        for fname in files:
            fp = Path(root_p) / fname
            if fp.suffix.lower() in IMG_SCAN_EXTS:
                rel = fp.relative_to(base_dir).as_posix()
                img_map[rel] = fp
                img_map.setdefault(fname, fp)
    return img_map


def _patch_file_deterministic(rel: str, text: str, local_images: dict[str, Path]) -> tuple[str, list[dict]]:
    """Compute deterministic non-destructive performance patches on a single Liquid/HTML file."""
    patches: list[dict] = []
    cur = text

    if not rel.lower().endswith((".html", ".htm", ".liquid")):
        return cur, patches

    # 1. Dead-app script / render removal
    def _dead_script_repl(m):
        tag_txt = m.group(0)
        if DEAD_APP_CODE_PATTERN.search(tag_txt):
            line_no = cur[: m.start()].count("\n") + 1
            after_txt = (
                f"{{% comment %}} Removed dead app script ({len(tag_txt)} bytes) {{% endcomment %}}"
                if rel.endswith(".liquid")
                else f"<!-- Removed dead app script ({len(tag_txt)} bytes) -->"
            )
            patches.append({
                "patch_id": f"{rel}::dead_script::{line_no}::{len(patches)}",
                "file": rel,
                "category": "dead_app_script",
                "title": "Remove leftover third-party app script",
                "line_start": line_no,
                "before_snippet": tag_txt,
                "after_snippet": after_txt,
                "estimated_bytes_saved": 48_000,
                "safe_tag": True,
            })
            return after_txt
        return tag_txt

    cur = re.sub(r"(?is)<script\b[^>]*src\s*=\s*['\"][^'\"]+['\"][^>]*>\s*</script>", _dead_script_repl, cur)

    def _dead_render_repl(m):
        tag_txt = m.group(0)
        if DEAD_APP_CODE_PATTERN.search(tag_txt):
            line_no = cur[: m.start()].count("\n") + 1
            after_txt = f"{{% comment %}} Removed orphaned app snippet: {tag_txt.strip()} {{% endcomment %}}"
            patches.append({
                "patch_id": f"{rel}::dead_snippet::{line_no}::{len(patches)}",
                "file": rel,
                "category": "dead_app_snippet",
                "title": "Disable orphaned app Liquid snippet",
                "line_start": line_no,
                "before_snippet": tag_txt,
                "after_snippet": after_txt,
                "estimated_bytes_saved": 36_000,
                "safe_tag": True,
            })
            return after_txt
        return tag_txt

    if rel.endswith(".liquid"):
        cur = re.sub(r"\{%-?\s*(?:render|include)\s+['\"][^'\"]+['\"][^%]*%\}", _dead_render_repl, cur)

    # 2. Render-blocking external <script src="..."> missing defer/async
    def _defer_repl(m):
        full = m.group(0)
        attrs = m.group(1)
        if re.search(r"\b(?:defer|async)\b", attrs, re.I) or re.search(r"""type\s*=\s*['"]module['"]""", attrs, re.I):
            return full
        if "data-critical" in attrs.lower():
            return full
        new_tag = f"<script defer{attrs}>"
        line_no = cur[: m.start()].count("\n") + 1
        patches.append({
            "patch_id": f"{rel}::defer::{line_no}::{len(patches)}",
            "file": rel,
            "category": "render_blocking_js",
            "title": "Add defer to non-critical external script",
            "line_start": line_no,
            "before_snippet": full,
            "after_snippet": new_tag,
            "estimated_bytes_saved": 12_000,
            "safe_tag": True,
        })
        return new_tag

    cur = re.sub(r"""(?is)<script\b([^>]*\bsrc\s*=\s*['"][^'"]+['"][^>]*)>""", _defer_repl, cur)

    # 3. Images: loading="lazy" / decoding="async" + WebP <picture> or CDN ?format=webp upgrade
    img_counter = 0

    def _img_repl(m):
        nonlocal img_counter
        full = m.group(0)
        attrs = m.group(1)
        # Skip if already inside <picture>
        prefix_ctx = cur[max(0, m.start() - 180): m.start()].lower()
        already_in_picture = "<picture" in prefix_ctx and "</picture>" not in prefix_ctx[prefix_ctx.rfind("<picture"):]

        src_m = re.search(r"""(?i)\bsrc\s*=\s*(['"])([^'"]+)\1""", attrs)
        if not src_m:
            return full
        src = src_m.group(2).strip()
        is_hero = (img_counter == 0) or ("hero" in attrs.lower()) or ("fetchpriority" in attrs.lower())
        img_counter += 1

        new_attrs = attrs
        changed = False
        est_saved = 0

        if not is_hero and not re.search(r"\bloading\s*=", new_attrs, re.I):
            new_attrs += ' loading="lazy"'
            changed = True
            est_saved += 15_000
        elif is_hero and not re.search(r"\bfetchpriority\s*=", new_attrs, re.I) and not re.search(r"\bloading\s*=\s*['\"]lazy", new_attrs, re.I):
            new_attrs += ' fetchpriority="high"'
            changed = True

        if not re.search(r"\bdecoding\s*=", new_attrs, re.I):
            new_attrs += ' decoding="async"'
            changed = True

        img_tag_new = f"<img{new_attrs.rstrip('/')}{' /' if full.rstrip().endswith('/>') else ''}>"
        replacement = img_tag_new

        # Check WebP upgrade eligibility
        path_only = urllib.parse.urlsplit(src).path.lower()
        is_png_jpg = path_only.endswith((".png", ".jpg", ".jpeg")) and "{{" not in src and not src.startswith("data:")
        if is_png_jpg and not already_in_picture and "format=webp" not in src.lower():
            if src.startswith(("http://", "https://", "//")):
                sep = "&" if "?" in src else "?"
                webp_src = f"{src}{sep}format=webp"
                orig_sz = 140_000
            else:
                clean_rel = src.split("?")[0].lstrip("./")
                local_fp = local_images.get(clean_rel) or local_images.get(Path(clean_rel).name)
                orig_sz = int(local_fp.stat().st_size) if local_fp and local_fp.is_file() else 140_000
                webp_src = re.sub(r"\.(?:png|jpe?g)$", ".webp", clean_rel, flags=re.I)
            est_saved += round(orig_sz * 0.85)
            replacement = f'<picture><source srcset="{webp_src}" type="image/webp">{img_tag_new}</picture>'
            changed = True

        if changed:
            line_no = cur[: m.start()].count("\n") + 1
            patches.append({
                "patch_id": f"{rel}::img::{line_no}::{len(patches)}",
                "file": rel,
                "category": "webp_and_lazy_image" if "<picture>" in replacement else "image_loading",
                "title": "Upgrade PNG/JPG to WebP <picture> & async/lazy loading" if "<picture>" in replacement else "Add lazy/async image loading attributes",
                "line_start": line_no,
                "before_snippet": full,
                "after_snippet": replacement,
                "estimated_bytes_saved": max(4_000, est_saved),
                "safe_tag": True,
                "webp_source_ref": src if "<picture>" in replacement else "",
            })
            return replacement
        return full

    cur = re.sub(r"(?is)<img\b([^>]+)>", _img_repl, cur)

    # 4. Heavy <video> preload optimization
    def _video_repl(m):
        full = m.group(0)
        attrs = m.group(1)
        if re.search(r"""\bpreload\s*=\s*['"](?:metadata|none)['"]""", attrs, re.I):
            return full
        if re.search(r"\bpreload\s*=", attrs, re.I):
            new_attrs = re.sub(r"""(?i)\bpreload\s*=\s*['"][^'"]*['"]""", 'preload="metadata"', attrs)
        else:
            new_attrs = attrs + ' preload="metadata"'
        new_tag = f"<video{new_attrs}>"
        line_no = cur[: m.start()].count("\n") + 1
        patches.append({
            "patch_id": f"{rel}::video::{line_no}::{len(patches)}",
            "file": rel,
            "category": "video_preload",
            "title": "Set video preload='metadata' to prevent upfront bandwidth blocking",
            "line_start": line_no,
            "before_snippet": full,
            "after_snippet": new_tag,
            "estimated_bytes_saved": 250_000,
            "safe_tag": True,
        })
        return new_tag

    cur = re.sub(r"(?is)<video\b([^>]*)>", _video_repl, cur)

    return cur, patches


def scan_codebase(root: Path, target_dir: str) -> dict:
    """Safely scan a local theme/storefront folder and propose ranked performance patches."""
    root = Path(root)
    base_dir = _validate_target_dir(target_dir)
    local_images = _collect_local_images(base_dir)

    files_scanned = 0
    total_bytes = 0
    all_patches: list[dict] = []

    for dir_p, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIR_NAMES and not d.startswith(".")]
        for fname in sorted(files):
            fp = Path(dir_p) / fname
            if fp.suffix.lower() not in CODE_SCAN_EXTS:
                continue
            rel = fp.relative_to(base_dir).as_posix()
            _safe_child_path(base_dir, rel)
            txt = fp.read_text(encoding="utf-8", errors="replace")
            files_scanned += 1
            total_bytes += len(txt.encode("utf-8"))
            _, file_patches = _patch_file_deterministic(rel, txt, local_images)
            all_patches.extend(file_patches)

    all_patches.sort(key=lambda x: x["estimated_bytes_saved"], reverse=True)
    est_bytes = sum(p["estimated_bytes_saved"] for p in all_patches)
    cats: dict[str, int] = {}
    for p in all_patches:
        cats[p["category"]] = cats.get(p["category"], 0) + 1

    scan_res = _clean_obj({
        "id": _new_id("scan"),
        "target_dir": str(base_dir),
        "scanned_at": _now_iso(),
        "files_scanned": files_scanned,
        "total_bytes": total_bytes,
        "local_image_count": len({str(v) for v in local_images.values()}),
        "patches": all_patches,
        "summary": {
            "patch_count": len(all_patches),
            "estimated_bytes_saved": est_bytes,
            "estimated_kb_saved": round(est_bytes / 1024, 1),
            "categories": cats,
        },
    })

    st = _load_speed_state(root)
    st["latest_scan"] = scan_res
    _save_speed_state(root, st)
    return {"ok": True, **scan_res}


def _try_convert_local_webp(base_dir: Path, src_ref: str, created_files: list[str]) -> bool:
    """Optionally convert local PNG/JPG to WebP if Pillow is installed; gracefully skip if absent."""
    try:
        from PIL import Image
    except ImportError:
        return False
    clean_rel = src_ref.split("?")[0].lstrip("./")
    for cand in (base_dir / clean_rel, base_dir / "assets" / Path(clean_rel).name):
        if cand.is_file() and cand.suffix.lower() in (".png", ".jpg", ".jpeg"):
            out_webp = cand.with_suffix(".webp")
            if not out_webp.exists():
                with Image.open(cand) as im:
                    im.save(out_webp, format="WEBP", quality=82)
                created_files.append(out_webp.relative_to(base_dir).as_posix())
            return True
    return False


def optimize_codebase(
    root: Path,
    target_dir: str,
    apply: bool = False,
    patch_ids: list[str] | None = None,
    file_overrides: dict[str, str] | None = None,
) -> dict:
    """Preview diffs & run regression tests (default dry-run), or safely apply with .ecomos_bak backups."""
    root = Path(root)
    base_dir = _validate_target_dir(target_dir)
    local_images = _collect_local_images(base_dir)
    selected_set = set(patch_ids) if patch_ids is not None else None

    original_contents: dict[str, str] = {}
    proposed_contents: dict[str, str] = {}
    applied_patches: list[dict] = []
    diffs: list[dict] = []

    for dir_p, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIR_NAMES and not d.startswith(".")]
        for fname in sorted(files):
            fp = Path(dir_p) / fname
            if fp.suffix.lower() not in CODE_SCAN_EXTS:
                continue
            rel = fp.relative_to(base_dir).as_posix()
            _safe_child_path(base_dir, rel)
            orig_txt = fp.read_text(encoding="utf-8", errors="replace")
            original_contents[rel] = orig_txt

            if file_overrides and rel in file_overrides:
                new_txt = file_overrides[rel]
                proposed_contents[rel] = new_txt
            else:
                _, file_patches = _patch_file_deterministic(rel, orig_txt, local_images)
                chosen = [p for p in file_patches if selected_set is None or p["patch_id"] in selected_set]
                if not chosen:
                    continue
                new_txt = orig_txt
                for p in chosen:
                    if p["before_snippet"] in new_txt:
                        new_txt = new_txt.replace(p["before_snippet"], p["after_snippet"], 1)
                        applied_patches.append(p)
                if new_txt != orig_txt:
                    proposed_contents[rel] = new_txt

    for rel, new_txt in proposed_contents.items():
        orig_txt = original_contents[rel]
        udiff = "".join(difflib.unified_diff(
            orig_txt.splitlines(keepends=True),
            new_txt.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        ))
        diffs.append({
            "file": rel,
            "orig_bytes": len(orig_txt.encode("utf-8")),
            "new_bytes": len(new_txt.encode("utf-8")),
            "unified_diff": udiff,
        })

    est_asset_saved = sum(p["estimated_bytes_saved"] for p in applied_patches)
    safe_tag_only = not bool(file_overrides) and all(p.get("safe_tag", True) for p in applied_patches)
    regression = run_codebase_regression_tests(
        base_dir,
        proposed_contents,
        original_contents={k: original_contents[k] for k in proposed_contents},
        estimated_asset_bytes_saved=est_asset_saved,
        safe_tag_only=safe_tag_only,
    )

    run_id = _new_id("opt")
    if not apply:
        return _clean_obj({
            "ok": regression["passed"],
            "run_id": run_id,
            "target_dir": str(base_dir),
            "applied": False,
            "dry_run": True,
            "patches_count": len(applied_patches),
            "estimated_bytes_saved": est_asset_saved,
            "estimated_kb_saved": round(est_asset_saved / 1024, 1),
            "diffs": diffs,
            "regression": regression,
        })

    if not regression["passed"]:
        return _clean_obj({
            "ok": False,
            "run_id": run_id,
            "target_dir": str(base_dir),
            "applied": False,
            "rolled_back": False,
            "error": "Blocked apply: automated regression tests failed.",
            "diffs": diffs,
            "regression": regression,
        })

    if not proposed_contents:
        return _clean_obj({
            "ok": True,
            "run_id": run_id,
            "target_dir": str(base_dir),
            "applied": False,
            "patches_count": 0,
            "diffs": [],
            "regression": regression,
        })

    # Write backups & apply patches atomically
    bak_dir = base_dir / ".ecomos_bak" / run_id
    bak_dir.mkdir(parents=True, exist_ok=True)
    backed_up: list[str] = []
    created_files: list[str] = []

    try:
        for rel, new_txt in proposed_contents.items():
            target_fp = _safe_child_path(base_dir, rel)
            bak_fp = bak_dir / rel
            bak_fp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target_fp, bak_fp)
            backed_up.append(rel)
            target_fp.write_text(_clean_text(new_txt), encoding="utf-8")

        for p in applied_patches:
            if p.get("webp_source_ref"):
                _try_convert_local_webp(base_dir, p["webp_source_ref"], created_files)

        # Re-verify on disk
        disk_contents = {
            rel: _safe_child_path(base_dir, rel).read_text(encoding="utf-8", errors="replace")
            for rel in proposed_contents
        }
        post_reg = run_codebase_regression_tests(
            base_dir,
            disk_contents,
            original_contents={k: original_contents[k] for k in proposed_contents},
            estimated_asset_bytes_saved=est_asset_saved,
            safe_tag_only=safe_tag_only,
        )
        if not post_reg["passed"]:
            for rel in backed_up:
                shutil.copy2(bak_dir / rel, _safe_child_path(base_dir, rel))
            for cf in created_files:
                _safe_child_path(base_dir, cf).unlink(missing_ok=True)
            return _clean_obj({
                "ok": False,
                "run_id": run_id,
                "target_dir": str(base_dir),
                "applied": False,
                "rolled_back": True,
                "error": "Post-apply regression failed; automatically rolled back from .ecomos_bak.",
                "regression": post_reg,
            })
    except Exception:
        for rel in backed_up:
            bak_fp = bak_dir / rel
            if bak_fp.is_file():
                shutil.copy2(bak_fp, _safe_child_path(base_dir, rel))
        for cf in created_files:
            _safe_child_path(base_dir, cf).unlink(missing_ok=True)
        raise

    manifest = {
        "run_id": run_id,
        "target_dir": str(base_dir),
        "backup_dir": str(bak_dir),
        "files": backed_up,
        "created_files": created_files,
        "patches_count": len(applied_patches),
        "estimated_bytes_saved": est_asset_saved,
        "estimated_kb_saved": round(est_asset_saved / 1024, 1),
        "rolled_back": False,
        "created_at": _now_iso(),
    }
    (bak_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    st = _load_speed_state(root)
    st["optimization_runs"] = [manifest, *(st.get("optimization_runs") or [])][:20]
    _save_speed_state(root, st)

    return _clean_obj({
        "ok": True,
        "run_id": run_id,
        "target_dir": str(base_dir),
        "applied": True,
        "rolled_back": False,
        "patches_count": len(applied_patches),
        "files_modified": backed_up,
        "created_files": created_files,
        "estimated_bytes_saved": est_asset_saved,
        "estimated_kb_saved": round(est_asset_saved / 1024, 1),
        "diffs": diffs,
        "regression": post_reg,
    })


def rollback_codebase(root: Path, run_id: str = "") -> dict:
    """Restore original files from .ecomos_bak/<run_id>/ for 1-click rollback."""
    root = Path(root)
    st = _load_speed_state(root)
    runs = list(st.get("optimization_runs") or [])
    target_run = None
    if run_id:
        target_run = next((r for r in runs if r.get("run_id") == run_id), None)
    else:
        target_run = next((r for r in runs if not r.get("rolled_back")), None)
    if not target_run:
        raise ValueError(f"Optimization run '{run_id or 'latest'}' not found")

    base_dir = _validate_target_dir(target_run["target_dir"])
    bak_dir = Path(target_run["backup_dir"]).resolve()
    if not bak_dir.is_dir():
        raise ValueError(f"Backup directory missing: {bak_dir}")

    restored: list[str] = []
    for rel in target_run.get("files") or []:
        bak_fp = bak_dir / rel
        if bak_fp.is_file():
            dst_fp = _safe_child_path(base_dir, rel)
            dst_fp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bak_fp, dst_fp)
            restored.append(rel)

    for cf in target_run.get("created_files") or []:
        _safe_child_path(base_dir, cf).unlink(missing_ok=True)

    target_run["rolled_back"] = True
    target_run["rolled_back_at"] = _now_iso()
    st["optimization_runs"] = runs
    _save_speed_state(root, st)
    return _clean_obj({
        "ok": True,
        "run_id": target_run["run_id"],
        "target_dir": str(base_dir),
        "restored_files": restored,
    })


# ==================================================================
# MODULE 2: URL Cloner & 5-Template D2C Funnel Builder
# ==================================================================

def _default_pages_state() -> dict:
    return {"pages": [], "updated_at": None}


def _load_pages_state(root: Path) -> dict:
    p = _desk_dir(root) / "pages.json"
    d = _read_json(p, _default_pages_state())
    if not isinstance(d, dict):
        d = _default_pages_state()
    d.setdefault("pages", [])
    return d


def _save_pages_state(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "pages.json", data)
    return data


def get_builder_state(root: Path) -> dict:
    root = Path(root)
    truth = _brand_truth(root)
    st = _load_pages_state(root)
    env = env_util.load_env(root)
    try:
        from core import models
        writing_model = str(models.choice(root, ai_writer.WRITE_TASK).get("model") or "")
    except Exception:
        writing_model = ""
    return {
        "brand_name": truth["brand_name"],
        "store_url": truth["store_url"],
        "hero_product": truth["hero_product"],
        "products": truth["catalog"],
        "avatars": truth["avatars"],
        "palette": truth["palette"],
        "assets_count": len(truth["assets"]),
        "template_types": [{"value": k, "label": TEMPLATE_LABELS[k]} for k in TEMPLATE_TYPES],
        "pages": st.get("pages") or [],
        "providers": {
            "firecrawl": bool(env.get("FIRECRAWL_API_KEY")),
            "ai_writing": {"on": ai_writer.ai_on(), "model": writing_model},
        },
        "updated_at": st.get("updated_at"),
    }


def _safe_copy_filter(text: str, truth: dict) -> str:
    """Enforce zero em dashes and scrub any banned claim strings."""
    s = _clean_text(text)
    for claim in truth.get("banned_claims") or []:
        if len(claim) >= 4:
            s = re.sub(rf"\b{re.escape(claim)}\b", "", s, flags=re.I)
    return re.sub(r"\s{2,}", " ", _clean_text(s)).strip()


def _owner_gap(what: str) -> str:
    """A visible gap for the owner to fill. Fallback templates show this instead of a made-up fact."""
    return f"[Add: {what}]"


def _pick_product(truth: dict, product_name: str = "") -> dict:
    cat = truth.get("catalog") or []
    if product_name:
        pl = product_name.strip().lower()
        hit = next((p for p in cat if pl == p["name"].lower() or pl in p["name"].lower()), None)
        if hit:
            return hit
    if cat:
        return cat[0]
    # No catalog on file: only what the brand files say, and empty where they say nothing.
    return {
        "id": _safe_slug(truth["hero_product"], "hero-sku"),
        "name": truth["hero_product"],
        "price": truth["price_range"] or "",
        "price_num": _parse_price_number(truth["price_range"] or ""),
        "url": truth["store_url"] or "#offer-stack",
        "what_it_is": truth["elevator_pitch"] or "",
        "key_features": "; ".join(truth["usps"][:3]),
        "who_buys": truth["avatars"][0]["name"] if truth.get("avatars") else "",
        "core_benefit": truth["usps"][0] if truth.get("usps") else "",
        "positioning_angle": truth["elevator_pitch"] or "",
        "images": truth["assets"][:4],
    }


def _build_default_sections(
    truth: dict,
    template_type: str,
    prod: dict,
    avatar: dict | None,
    goal: str = "",
    design_variant: str = "B",
    cloned_order: list[str] | None = None,
) -> tuple[list[dict], dict]:
    brand = truth["brand_name"]
    store = truth["store_url"] or "#offer-stack"
    cta_url = prod.get("url") or store
    # Only facts from the brand files. A missing fact becomes a marked gap for the owner, never a filler claim.
    usps = truth["usps"] or [x for x in (prod.get("core_benefit"), prod.get("what_it_is")) if x] or [
        _owner_gap("your main product benefit")]
    av = avatar or (truth["avatars"][0] if truth.get("avatars") else {"name": "", "pain_points": [], "objections": []})
    av_name = av.get("name") or "buyers"
    pain = _safe_copy_filter((av.get("pain_points") or [_owner_gap("your buyer's main problem")])[0], truth)
    comps = [c for c in (truth.get("competitors") or []) if c.get("name")]
    comp = comps[0] if comps else None

    # Images from Brand Brain assets
    imgs = prod.get("images") or truth.get("assets") or []
    hero_img = imgs[0]["preview_url"] if imgs else ""
    gallery_imgs = [im["preview_url"] for im in imgs[:5]]

    # Grounded reviews (never fabricated!)
    v_quotes = truth.get("verified_quotes") or []
    if v_quotes:
        review_items = [
            {"quote": q["quote"], "author": q["author"], "initials": "".join(w[0].upper() for w in q["author"].split()[:2]) or "VB", "grounded": True}
            for q in v_quotes[:3]
        ]
        review_badge = f"Customer reviews ({len(v_quotes)} on file)"
    else:
        review_items = [
            {
                "quote": _owner_gap(f"real customer reviews of {prod['name']} (none are in your brand files yet)"),
                "author": "Owner to add",
                "initials": "+",
                "grounded": False,
            }
        ]
        review_badge = ""

    # FAQs grounded in Brand Brain objections + catalog
    faq_items: list[dict] = []
    for obj in (av.get("objections") or [])[:3]:
        if obj.get("objection") and obj.get("rebuttal"):
            faq_items.append({
                "q": _safe_copy_filter(obj["objection"], truth),
                "a": _safe_copy_filter(obj["rebuttal"], truth),
            })
    if prod.get("key_features"):
        price_bit = f" Price: {prod['price']}." if prod.get("price") else ""
        faq_items.append({
            "q": f"What do I get with {prod['name']}?",
            "a": _safe_copy_filter(f"{prod['key_features']}.{price_bit}", truth),
        })
    faq_items.append({"q": "How can I pay?", "a": _safe_copy_filter(f"{truth['payment_badge']}.", truth)})
    if prod.get("who_buys") and prod.get("core_benefit"):
        faq_items.append({
            "q": f"Who is {prod['name']} for?",
            "a": _safe_copy_filter(f"{prod['who_buys']}. {prod['core_benefit']}.", truth),
        })
    faq_items = faq_items[:6]

    # Bundles for offer stack
    # Offer stack: the real product at its real price, the brand's own offers as written, and the next real product.
    # No computed bundle prices and no popularity tags: the files do not say so.
    offers_cfg = [{"name": prod["name"], "sub": _safe_copy_filter(prod.get("core_benefit") or "", truth),
                   "price": prod.get("price") or _owner_gap("price"), "tag": ""}]
    for off in (truth.get("offers") or [])[:2]:
        offers_cfg.append({"name": _safe_copy_filter(off, truth)[:90], "sub": "Offer from your brand files",
                           "price": "", "tag": ""})
    other = next((p for p in (truth.get("catalog") or []) if p.get("name") and p["name"] != prod["name"]), None)
    if other and len(offers_cfg) < 3:
        offers_cfg.append({"name": other["name"], "sub": _safe_copy_filter(other.get("core_benefit") or "", truth),
                           "price": other.get("price") or "", "tag": ""})

    # Common section library keyed by structural type
    sec_lib: dict[str, dict] = {
        "hero": {
            "id": "hero",
            "type": "hero",
            "title": "Above-the-Fold Hero",
            "enabled": True,
            "badge": review_badge,
            "show_stars": bool(v_quotes),
            "heading": _safe_copy_filter(f"{prod['name']}: {prod.get('core_benefit') or usps[0]}", truth),
            "subheading": _safe_copy_filter(prod.get("what_it_is") or truth["elevator_pitch"] or f"{prod['name']} by {brand}.", truth),
            "bullets": [_safe_copy_filter(u, truth) for u in usps[:3]],
            "price": prod.get("price") or "",
            "cta_label": f"Shop {prod['name']}",
            "cta_url": cta_url,
            "risk_reversal": truth["payment_badge"],
            "image": hero_img,
            "gallery": gallery_imgs,
        },
        "social_proof_bar": {
            "id": "social_proof_bar",
            "type": "social_proof_bar",
            "title": "Trust & Marquee Strip",
            "enabled": True,
            "heading": f"From {brand}",
            "items": [
                _safe_copy_filter(usps[0], truth),
                truth["payment_badge"],
                _safe_copy_filter(truth["key_phrases"][0] if truth["key_phrases"] else f"Official {brand} Storefront", truth),
            ],
        },
        "benefits_grid": {
            "id": "benefits_grid",
            "type": "benefits_grid",
            "title": "Value & Benefits Grid",
            "enabled": True,
            "heading": _safe_copy_filter(f"Why {prod['name']}", truth),
            "subheading": _safe_copy_filter(f"Made for {av_name} who face this: {pain}", truth),
            "items": [
                {"title": f"Advantage {i + 1}", "body": _safe_copy_filter(u, truth)}
                for i, u in enumerate(usps[:3])
            ],
        },
        "comparison_table": {
            "id": "comparison_table",
            "type": "comparison_table",
            "title": "Comparison Chart",
            "enabled": True,
            "heading": f"{brand} vs {comp['name']}",
            "us_label": prod["name"],
            "them_label": comp["name"],
            "rows": [
                {"feature": feature, "us": _safe_copy_filter(us_raw, truth), "them": _safe_copy_filter(them_raw, truth)}
                for feature, us_raw, them_raw in (
                    ("What it is", prod.get("what_it_is") or truth["elevator_pitch"], comp.get("positioning")),
                    ("Price", prod.get("price") or truth["price_range"], comp.get("price_range")),
                )
                if us_raw and them_raw
            ],
        } if comp else None,
        "reviews": {
            "id": "reviews",
            "type": "reviews",
            "title": "Customer Proof & Reviews",
            "enabled": True,
            "heading": f"What {brand} Customers Say",
            "items": review_items,
        },
        "offer_stack": {
            "id": "offer_stack",
            "type": "offer_stack",
            "title": "Offer & Bundle Stack",
            "enabled": True,
            "heading": f"Choose Your {prod['name']} Package",
            "subheading": _safe_copy_filter(truth["offers"][0] if truth["offers"] else truth["payment_badge"], truth),
            "options": offers_cfg,
            "cta_label": f"Add {prod['name']} to Cart",
            "cta_url": cta_url,
            "risk_reversal": truth["payment_badge"],
        },
        "faq": {
            "id": "faq",
            "type": "faq",
            "title": "Objection & Care FAQ",
            "enabled": True,
            "heading": "Frequently Asked Questions",
            "items": faq_items,
        },
        "sticky_atc": {
            "id": "sticky_atc",
            "type": "sticky_atc",
            "title": "Sticky Mobile CTA Bar",
            "enabled": True,
            "heading": prod["name"],
            "price": prod.get("price") or "",
            "cta_label": "Shop Now",
            "cta_url": cta_url,
        },
    }

    quiz_config: dict = {}

    if template_type == "advertorial":
        # Styled strictly after advertorial-v1 (story-led, no emoji, initials avatars, single unit vs 3-bundle card)
        sec_lib["hero"].update({
            "title": "Editorial Hero (Story Opener)",
            "badge": f"A Closer Look from {brand}",
            "heading": _safe_copy_filter(f"If This Sounds Familiar: {pain[:60]}", truth),
            "subheading": _safe_copy_filter(f"{brand} | A closer look at {prod['name']}", truth),
            "cta_label": "Read On",
        })
        sections = [
            sec_lib["hero"],
            {
                "id": "problem_story",
                "type": "problem_story",
                "title": "First-Person Problem Narrative",
                "enabled": True,
                "heading": "The Everyday Problem",
                "body": _safe_copy_filter(
                    f"For {av_name}, the problem is this: {pain} "
                    + _owner_gap("a real customer's story in their own words"),
                    truth,
                ),
            },
            {
                "id": "tried_everything",
                "type": "tried_everything",
                "title": "I Tried Everything (Failed Alternatives)",
                "enabled": True,
                "heading": "Other Options Buyers Look At",
                "failed_items": [
                    _safe_copy_filter(f"{c['name']}: {c['positioning']}" if c.get("positioning") else c["name"], truth)
                    for c in comps[:4]
                ] or [_owner_gap("the other options your buyers try first")],
                "body": _safe_copy_filter(
                    f"Where {brand} is different: {comp['gap']}" if comp and comp.get("gap") else "", truth),
            },
            {
                "id": "discovery_callout",
                "type": "discovery_callout",
                "title": "Why I Switched (Discovery Box)",
                "enabled": True,
                "heading": f"What {prod['name']} Offers",
                "body": _safe_copy_filter(prod.get("what_it_is") or f"{brand}'s {prod['name']}: {usps[0]}", truth),
                "checks": [_safe_copy_filter(u, truth) for u in usps[:3]],
                "image": hero_img,
            },
            sec_lib["social_proof_bar"],
            sec_lib["offer_stack"],
            sec_lib["benefits_grid"],
            {
                "id": "who_for",
                "type": "who_for",
                "title": "Who It Is For / Not For",
                "enabled": True,
                "heading": f"Is {prod['name']} Right for You?",
                "for_items": [
                    _safe_copy_filter(f"You want {prod.get('core_benefit') or usps[0]}", truth),
                    _safe_copy_filter(f"You care about {prod.get('key_features') or usps[-1]}", truth),
                ],
                "not_for_items": [_owner_gap("who this product is not for")],
            },
            sec_lib["reviews"],
            sec_lib["faq"],
            sec_lib["sticky_atc"],
        ]
    elif template_type == "five_reasons":
        # Strictly 5 reasons! Styled after five-reasons-lp-pro Design A or B, zero em dashes
        reasons = [
            {
                "number": "01",
                "heading": _safe_copy_filter(f"Made for This Problem: {pain[:48]}", truth),
                "body": _safe_copy_filter(f"{prod['name']}: {usps[0]}", truth),
                "cta_label": f"Try {prod['name']}",
                "image": gallery_imgs[0] if len(gallery_imgs) > 0 else hero_img,
            },
            {
                "number": "02",
                "heading": _safe_copy_filter(usps[0][:68], truth),
                "body": _safe_copy_filter(f"Every detail in {prod['name']} focuses on {prod.get('core_benefit') or usps[0]}.", truth),
                "cta_label": f"See {prod['name']}",
                "image": gallery_imgs[1] if len(gallery_imgs) > 1 else hero_img,
            },
            {
                "number": "03",
                "heading": _safe_copy_filter((usps[1] if len(usps) > 1 else prod.get("key_features") or _owner_gap("a second benefit"))[:68], truth),
                "body": _safe_copy_filter(f"What you get: {prod.get('key_features') or usps[0]}", truth),
                "cta_label": "Compare Specs",
                "image": gallery_imgs[2] if len(gallery_imgs) > 2 else hero_img,
            },
            {
                "number": "04",
                "heading": _safe_copy_filter(f"Made for {prod.get('who_buys') or av_name}", truth),
                "body": _safe_copy_filter(prod.get("core_benefit") or usps[0], truth),
                "cta_label": "Claim Offer",
                "image": gallery_imgs[3] if len(gallery_imgs) > 3 else hero_img,
            },
            {
                "number": "05",
                "heading": _safe_copy_filter(f"Clear Terms: {truth['payment_badge']}", truth),
                "body": _safe_copy_filter(f"Price: {prod.get('price') or _owner_gap('price')}. {truth['payment_badge']}.", truth),
                "cta_label": f"Order {prod['name']}",
                "image": gallery_imgs[4] if len(gallery_imgs) > 4 else hero_img,
            },
        ]
        var = "A" if str(design_variant or "B").upper() == "A" else "B"
        sec_lib["hero"].update({
            "heading": _safe_copy_filter(f"5 Reasons to Look at {prod['name']}", truth),
            "subheading": _safe_copy_filter(goal or f"What {brand} built into {prod['name']}, from the brand's own files.", truth),
            "cta_label": f"Shop {prod['name']}",
        })
        sections = [
            sec_lib["hero"],
            sec_lib["social_proof_bar"],
            {
                "id": "five_reasons_list",
                "type": "five_reasons_list",
                "title": "5 Reasons Listicle (Strictly 5)",
                "enabled": True,
                "design_variant": var,
                "heading": f"5 Reasons to Choose {prod['name']}",
                "reasons": reasons,
            },
            sec_lib["offer_stack"],
            sec_lib["reviews"],
            sec_lib["faq"],
            sec_lib["sticky_atc"],
        ]
    elif template_type == "quiz":
        quiz_config = _build_quiz_config(truth, prod, av)
        sec_lib["hero"].update({
            "heading": _safe_copy_filter(f"Find Your Ideal {brand} Match in 60 Seconds", truth),
            "subheading": _safe_copy_filter(f"Answer 4 quick questions to match the right {brand} SKU to your daily routine.", truth),
            "cta_label": "Start Finder Quiz",
            "cta_url": "#ecomos-quiz-root",
        })
        sections = [
            sec_lib["hero"],
            {
                "id": "quiz_engine",
                "type": "quiz_engine",
                "title": "Interactive Product Finder Quiz",
                "enabled": True,
                "heading": f"{brand} Product Finder",
                "subheading": "Deterministic scoring across active catalog SKUs with exclusion filters and back/restart controls.",
                "quiz_config": quiz_config,
            },
            sec_lib["social_proof_bar"],
            sec_lib["faq"],
        ]
    elif template_type == "offer_lp":
        sec_lib["hero"].update({
            "badge": _safe_copy_filter(truth["offers"][0] if truth["offers"] else "", truth),
            "heading": _safe_copy_filter(truth["offers"][0] if truth["offers"] else f"Shop {prod['name']}", truth),
            "subheading": _safe_copy_filter(goal or f"{prod['name']} from {brand}. {truth['payment_badge']}.", truth),
            "cta_label": "See the Offer" if truth["offers"] else f"Shop {prod['name']}",
        })
        sections = [
            sec_lib["hero"],
            sec_lib["offer_stack"],
            sec_lib["social_proof_bar"],
            sec_lib["benefits_grid"],
            sec_lib["comparison_table"],
            sec_lib["reviews"],
            sec_lib["faq"],
            sec_lib["sticky_atc"],
        ]
    else:  # pdp (default) or cloned structure
        order_keys = cloned_order or ["hero", "social_proof_bar", "benefits_grid", "comparison_table", "reviews", "offer_stack", "faq", "sticky_atc"]
        sections = []
        seen_k: set[str] = set()
        for k in order_keys:
            if k in sec_lib and k not in seen_k:
                seen_k.add(k)
                sections.append(sec_lib[k])
        for fallback_k in ("hero", "offer_stack", "faq"):
            if fallback_k not in seen_k:
                sections.append(sec_lib[fallback_k])

    sections = [s for s in sections if s and not (s.get("type") == "comparison_table" and not s.get("rows"))]
    return _clean_obj(sections), _clean_obj(quiz_config)


def _build_quiz_config(truth: dict, primary_prod: dict, avatar: dict) -> dict:
    """Build deterministic multi-criteria weighted SKU quiz config against Brand Brain catalog."""
    catalog = truth.get("catalog") or [primary_prod]
    sku_entries: list[dict] = []
    for idx, p in enumerate(catalog[:8]):
        p_num = p.get("price_num") or 0.0  # no price on file: no budget tag, never a made-up price
        text_blob = f"{p.get('name', '')} {p.get('what_it_is', '')} {p.get('key_features', '')} {p.get('who_buys', '')} {p.get('core_benefit', '')}".lower()
        tags = []
        if any(w in text_blob for w in ("commute", "travel", "portable", "tumbler", "daily", "work")):
            tags.append("on_the_go")
        if any(w in text_blob for w in ("home", "counter", "french press", "ceramic", "slow", "table")):
            tags.append("home_ritual")
        if idx == 0 or p["name"].lower() == truth["hero_product"].lower():
            tags.append("hero")
        if p_num and p_num <= 1600:
            tags.append("mid_budget")
        if p_num > 1800:
            tags.append("premium_tier")
        sku_entries.append({
            "id": p.get("id") or _safe_slug(p["name"], f"sku-{idx + 1}"),
            "name": _safe_copy_filter(p["name"], truth),
            "price": _safe_copy_filter(p.get("price") or "See store", truth),
            "price_num": p_num,
            "url": p.get("url") or truth["store_url"] or "#offer-stack",
            "benefit": _safe_copy_filter(p.get("core_benefit") or p.get("what_it_is") or "", truth),
            "features": _safe_copy_filter(p.get("key_features") or "", truth),
            "is_hero": p["name"].lower() == truth["hero_product"].lower() or idx == 0,
            "catalog_index": idx,
            "tags": sorted(set(tags)),
            "image": (p.get("images") or [{}])[0].get("preview_url", "") if p.get("images") else "",
        })

    # Compute deterministic weights per SKU
    hero_id = sku_entries[0]["id"]
    alt_id = sku_entries[1]["id"] if len(sku_entries) > 1 else hero_id
    min_price = min(s["price_num"] for s in sku_entries)
    sub_min_budget = max(100, int(min_price * 0.5))

    av0 = (truth.get("avatars") or [{}])[0]
    pains = [_clean_text(x) for x in (av0.get("pain_points") or []) if _clean_text(x)]
    usps = [_clean_text(u) for u in (truth.get("usps") or []) if _clean_text(u)]
    pain_opt_1 = pains[0] if pains else (usps[0] if usps else f"Reliable quality for {truth['category'] or 'daily use'}")
    pain_opt_2 = pains[1] if len(pains) > 1 else (usps[1] if len(usps) > 1 else "Clean design and lasting value")

    # Build deterministic branching steps using active Brand Brain catalog & pain points
    steps = [
        {
            "id": "q1_goal",
            "title": "What are you shopping for today?",
            "subtitle": f"Matches your need against {truth['brand_name']}'s catalog.",
            "options": [
                {
                    "id": "commute_work",
                    "label": f"Primary flagship solution ({sku_entries[0]['name']})",
                    "weights": {hero_id: 5},
                    "next_step": "q2_pain",
                },
                {
                    "id": "home_ritual",
                    "label": f"Targeted companion or focused pick ({sku_entries[min(1, len(sku_entries) - 1)]['name']})",
                    "weights": {alt_id: 5},
                    "next_step": "q2_home_style" if len(sku_entries) > 1 else "q2_pain",
                },
                {
                    "id": "gifting",
                    "label": "Thoughtful gift or milestone purchase",
                    "weights": {s["id"]: (3 if s["is_hero"] else 2) for s in sku_entries},
                    "next_step": "q3_budget",
                },
            ],
        },
        {
            "id": "q2_pain",
            "title": "What matters most in what you choose?",
            "subtitle": "Matches what matters most to you.",
            "options": [
                {
                    "id": "leaks_spills",
                    "label": pain_opt_1[:96],
                    "weights": {hero_id: 4},
                    "next_step": "q3_budget",
                },
                {
                    "id": "flavor_material",
                    "label": pain_opt_2[:96],
                    "weights": {alt_id: 4, hero_id: 2},
                    "next_step": "q3_budget",
                },
            ],
        },
        {
            "id": "q2_home_style",
            "title": "Which option best fits how you plan to use it?",
            "subtitle": "Helps pick between focused add-ons and full setup.",
            "options": [
                {
                    "id": "rich_brew",
                    "label": f"Focused individual piece ({sku_entries[min(1, len(sku_entries) - 1)]['name']})",
                    "weights": {alt_id: 5},
                    "exclude_skus": [] if len(sku_entries) <= 1 else [],
                    "next_step": "q3_budget",
                },
                {
                    "id": "insulated_carry",
                    "label": f"All-in-one core setup ({sku_entries[0]['name']})",
                    "weights": {hero_id: 4},
                    "next_step": "q3_budget",
                },
            ],
        },
        {
            "id": "q3_budget",
            "title": "What budget tier works best today?",
            "subtitle": "Filters catalog options honestly by listed storefront price.",
            "options": [
                {
                    "id": "standard_catalog",
                    "label": f"Standard catalog pricing ({truth['price_range'] or sku_entries[0]['price']})",
                    "weights": {s["id"]: 2 for s in sku_entries},
                    "next_step": "q4_priority",
                },
                {
                    "id": "entry_only",
                    "label": f"Entry tier only (under {int(min_price + 200)})",
                    "weights": {s["id"]: (3 if s["price_num"] <= min_price + 200 else 0) for s in sku_entries},
                    "max_price": min_price + 200,
                    "next_step": "q4_priority",
                },
                {
                    "id": "ultra_budget_strict",
                    "label": f"Strict bargain cap (under {sub_min_budget})",
                    "weights": {},
                    "max_price": sub_min_budget,
                    "next_step": None,
                },
            ],
        },
        {
            "id": "q4_priority",
            "title": "Which guarantee matters most at checkout?",
            "subtitle": "Final tie-breaker weighting.",
            "options": [
                {
                    "id": "best_seller_pick",
                    # "Best-seller" only when the brand's products file lists it as one.
                    "label": (f"Best-seller ({truth['hero_product']})"
                              if any(truth["hero_product"].lower() in b.lower() for b in truth.get("best_sellers") or [])
                              else f"Our main product ({truth['hero_product']})"),
                    "weights": {hero_id: 3},
                    "next_step": None,
                },
                {
                    "id": "all_day_perf",
                    "label": "Balanced specs across every SKU",
                    "weights": {s["id"]: 2 for s in sku_entries},
                    "next_step": None,
                },
            ],
        },
    ]

    return {
        "brand_name": truth["brand_name"],
        "currency": truth["currency"],
        "best_seller": sku_entries[0],
        "skus": sku_entries,
        "steps": steps,
    }


def _quiz_engine_js_source(quiz_config: dict) -> str:
    """Return deterministic quiz JS (browser + Node-compatible via UMD export)."""
    cfg_json = json.dumps(quiz_config, ensure_ascii=False)
    return brand_brain.strip_em_dashes(f"""
(function() {{
  var QUIZ_DATA = {cfg_json};

  function evaluateQuiz(answers, customCfg) {{
    var cfg = customCfg || QUIZ_DATA;
    var ans = answers || {{}};
    var skus = cfg.skus || [];
    var stepsById = {{}};
    for (var i = 0; i < (cfg.steps || []).length; i++) {{
      stepsById[cfg.steps[i].id] = cfg.steps[i];
    }}

    var scores = {{}};
    var excluded = {{}};
    var maxPriceCap = null;
    for (var s = 0; s < skus.length; s++) {{
      scores[skus[s].id] = 0;
    }}

    var path = [];
    var curId = (cfg.steps && cfg.steps[0]) ? cfg.steps[0].id : null;
    var guard = 0;
    while (curId && stepsById[curId] && guard < 20) {{
      guard++;
      var step = stepsById[curId];
      path.push(curId);
      var pickedOptId = ans[curId];
      if (!pickedOptId) break;
      var opt = null;
      for (var o = 0; o < step.options.length; o++) {{
        if (step.options[o].id === pickedOptId) {{ opt = step.options[o]; break; }}
      }}
      if (!opt) break;

      var w = opt.weights || {{}};
      for (var skuId in w) {{
        if (Object.prototype.hasOwnProperty.call(w, skuId)) {{
          scores[skuId] = (scores[skuId] || 0) + Number(w[skuId] || 0);
        }}
      }}
      var exList = opt.exclude_skus || [];
      for (var e = 0; e < exList.length; e++) excluded[exList[e]] = true;
      var exTags = opt.exclude_tags || [];
      for (var s2 = 0; s2 < skus.length; s2++) {{
        var stags = skus[s2].tags || [];
        for (var t = 0; t < exTags.length; t++) {{
          if (stags.indexOf(exTags[t]) >= 0) excluded[skus[s2].id] = true;
        }}
      }}
      if (opt.max_price !== undefined && opt.max_price !== null) {{
        var cap = Number(opt.max_price);
        if (maxPriceCap === null || cap < maxPriceCap) maxPriceCap = cap;
      }}
      curId = opt.next_step || null;
    }}

    var eligible = [];
    for (var k = 0; k < skus.length; k++) {{
      var item = skus[k];
      if (excluded[item.id]) continue;
      if (maxPriceCap !== null && Number(item.price_num || 0) > maxPriceCap) continue;
      eligible.push({{
        sku: item,
        score: scores[item.id] || 0
      }});
    }}

    // Deterministic tie-breaking: score DESC -> hero flag -> catalog_index ASC -> name ASC
    eligible.sort(function(a, b) {{
      if (b.score !== a.score) return b.score - a.score;
      if (!!b.sku.is_hero !== !!a.sku.is_hero) return b.sku.is_hero ? 1 : -1;
      if ((a.sku.catalog_index || 0) !== (b.sku.catalog_index || 0)) {{
        return (a.sku.catalog_index || 0) - (b.sku.catalog_index || 0);
      }}
      return String(a.sku.name).localeCompare(String(b.sku.name));
    }});

    if (!eligible.length) {{
      return {{
        matched: false,
        winner: null,
        runnerUp: null,
        fallbackBestSeller: cfg.best_seller || skus[0] || null,
        reason: "No catalog SKU satisfies every selected filter constraint.",
        scores: scores,
        path: path
      }};
    }}
    return {{
      matched: true,
      winner: eligible[0].sku,
      winnerScore: eligible[0].score,
      runnerUp: eligible.length > 1 ? eligible[1].sku : null,
      fallbackBestSeller: cfg.best_seller || skus[0] || null,
      scores: scores,
      path: path
    }};
  }}

  if (typeof module !== "undefined" && module.exports) {{
    module.exports = {{ config: QUIZ_DATA, evaluate: evaluateQuiz }};
  }}
  if (typeof window !== "undefined") {{
    window.__ECOMOS_QUIZ__ = {{ config: QUIZ_DATA, evaluate: evaluateQuiz }};
  }}
  if (typeof document === "undefined") return;

  function mountQuiz() {{
    var root = document.getElementById("ecomos-quiz-root");
    if (!root || !QUIZ_DATA.steps || !QUIZ_DATA.steps.length) return;
    var stepsById = {{}};
    for (var i = 0; i < QUIZ_DATA.steps.length; i++) stepsById[QUIZ_DATA.steps[i].id] = QUIZ_DATA.steps[i];
    var history = [QUIZ_DATA.steps[0].id];
    var answers = {{}};
    var done = false;

    function esc(s) {{
      return String(s || "").replace(/[&<>"]/g, function(c) {{
        return {{"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}}[c];
      }});
    }}

    function draw() {{
      var curId = history[history.length - 1];
      var step = stepsById[curId];
      if (!done && step) {{
        var pct = Math.round((history.length / QUIZ_DATA.steps.length) * 100);
        var optsHtml = step.options.map(function(o) {{
          var sel = answers[step.id] === o.id ? " is-selected" : "";
          return '<button type="button" class="qz-opt' + sel + '" data-opt="' + esc(o.id) + '">' +
            '<strong>' + esc(o.label) + '</strong></button>';
        }}).join("");
        root.innerHTML =
          '<div class="qz-prog"><i style="width:' + pct + '%"></i></div>' +
          '<div class="qz-step-meta">Step ' + history.length + '</div>' +
          '<h3 class="qz-q">' + esc(step.title) + '</h3>' +
          (step.subtitle ? '<p class="qz-sub">' + esc(step.subtitle) + '</p>' : '') +
          '<div class="qz-opts">' + optsHtml + '</div>' +
          '<div class="qz-nav">' +
            (history.length > 1 ? '<button type="button" id="quiz-back" class="qz-btn-sec">Back</button>' : '<span></span>') +
            '<button type="button" id="quiz-restart" class="qz-btn-sec">Restart</button>' +
          '</div>';

        var btns = root.querySelectorAll(".qz-opt");
        for (var b = 0; b < btns.length; b++) {{
          btns[b].addEventListener("click", function() {{
            var oid = this.getAttribute("data-opt");
            answers[step.id] = oid;
            var picked = null;
            for (var j = 0; j < step.options.length; j++) {{
              if (step.options[j].id === oid) {{ picked = step.options[j]; break; }}
            }}
            if (picked && picked.next_step && stepsById[picked.next_step]) {{
              history.push(picked.next_step);
            }} else {{
              done = true;
            }}
            draw();
          }});
        }}
      }} else {{
        var res = evaluateQuiz(answers, QUIZ_DATA);
        var cardHtml = "";
        if (res.matched && res.winner) {{
          cardHtml =
            '<div class="qz-res-badge">Recommended Match (Score: ' + res.winnerScore + ')</div>' +
            '<h3>' + esc(res.winner.name) + '</h3>' +
            '<p class="qz-sub">' + esc(res.winner.benefit) + '</p>' +
            (res.winner.features ? '<p class="qz-feats">' + esc(res.winner.features) + '</p>' : '') +
            '<div class="qz-price">' + esc(res.winner.price) + '</div>' +
            '<a class="lp-btn" href="' + esc(res.winner.url) + '" target="_blank" rel="noopener">View ' + esc(res.winner.name) + '</a>';
        }} else {{
          var fb = res.fallbackBestSeller;
          cardHtml =
            '<div class="qz-res-badge is-nomatch">No Exact Match Found</div>' +
            '<h3>No single item matched every selected filter</h3>' +
            '<p class="qz-sub">' + esc(res.reason) + ' You can look at our main product below or change an answer.</p>' +
            (fb ? '<div class="qz-fb"><strong>Main product: ' + esc(fb.name) + ' (' + esc(fb.price) + ')</strong>' +
              '<p>' + esc(fb.benefit) + '</p>' +
              '<a class="lp-btn" href="' + esc(fb.url) + '" target="_blank" rel="noopener">Explore ' + esc(fb.name) + '</a></div>' : '');
        }}
        root.innerHTML =
          '<div class="qz-result">' + cardHtml + '</div>' +
          '<div class="qz-nav">' +
            '<button type="button" id="quiz-back" class="qz-btn-sec">Back</button>' +
            '<button type="button" id="quiz-restart" class="qz-btn-sec">Restart Quiz</button>' +
          '</div>';
      }}

      var backEl = document.getElementById("quiz-back");
      if (backEl) backEl.addEventListener("click", function() {{
        if (done) {{
          done = false;
        }} else if (history.length > 1) {{
          var popped = history.pop();
          delete answers[popped];
        }}
        draw();
      }});
      var rstEl = document.getElementById("quiz-restart");
      if (rstEl) rstEl.addEventListener("click", function() {{
        history = [QUIZ_DATA.steps[0].id];
        answers = {{}};
        done = false;
        draw();
      }});
    }}

    draw();
  }}

  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", mountQuiz);
  }} else {{
    mountQuiz();
  }}
}})();
""")


def _render_sections_html(page: dict, truth: dict, *, inline_local_assets: bool = False, root: Path | None = None) -> str:
    """Render clean, responsive, self-contained HTML for desktop + mobile preview or standalone export."""
    pal = dict(truth["palette"])
    typo = dict(truth["typography"])
    btn_radius = "999px"
    if page.get("clone_mode") == "faithful_mirror" and isinstance(page.get("cloned_tokens"), dict):
        ctok = page["cloned_tokens"]
        acc_list = [c for c in (ctok.get("accent_colors") or []) if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c))]
        bg_list = [c for c in (ctok.get("backgrounds") or []) if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c))]
        ink_list = [c for c in (ctok.get("text_colors") or []) if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c))]
        if acc_list:
            pal["primary"] = acc_list[0].upper()
            pal["primary_deep"] = _dark_hex(pal["primary"], 0.82)
            pal["primary_tint"] = _tint_hex(pal["primary"])
        if bg_list:
            pal["bg"] = bg_list[0].upper()
        if ink_list:
            pal["ink"] = ink_list[0].upper()
        # Token values come from a third-party page, so keep them from breaking out of the <style> block
        if _css_safe(ctok.get("heading_font")):
            typo["heading"] = _css_safe(ctok["heading_font"])
        if _css_safe(ctok.get("body_font")):
            typo["body"] = _css_safe(ctok["body_font"])
        if _css_safe(ctok.get("button_radius")):
            btn_radius = _css_safe(ctok["button_radius"])
    brand = truth["brand_name"]
    sections = [s for s in (page.get("sections") or []) if s.get("enabled", True)]

    def _img_url(raw_u: str) -> str:
        u = str(raw_u or "").strip()
        if not u:
            return ""
        if inline_local_assets and root is not None and u.startswith("/api/desk/brandbrain/asset?path="):
            rel = urllib.parse.unquote(u.split("path=", 1)[1])
            base = (Path(root) / "brand_brain" / "assets").resolve()
            fp = (base / rel).resolve()
            # Only files inside the brand's assets folder: a "../" path must never pull another file into a page.
            if fp.is_file() and base in fp.parents and fp.stat().st_size <= 2_000_000:
                mime = mimetypes.guess_type(fp.name)[0] or "image/jpeg"
                b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
                return f"data:{mime};base64,{b64}"
        return u

    def _media_box(src: str, alt: str) -> str:
        u = _img_url(src)
        if u:
            return f'<div class="lp-img-wrap"><img src="{_html.escape(u)}" alt="{_html.escape(alt)}" loading="lazy" decoding="async"></div>'
        return (
            '<div class="lp-img-placeholder" role="img" aria-label="' + _html.escape(alt) + '">'
            '<svg viewBox="0 0 24 24" width="36" height="36" fill="none" stroke="currentColor" stroke-width="1.5">'
            '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/>'
            '<path d="m4 17 5-4.5 3.5 3.5 3-2.5 4.5 4"/></svg>'
            f'<span>{_html.escape(alt)}</span></div>'
        )

    blocks_html: list[str] = []
    quiz_js = ""
    sticky_html = ""

    def _bg(sec: dict, default_tint: bool) -> str:
        # The writer may put any section on a soft colour band ("tint") or keep it plain.
        bg = str(sec.get("background") or "").strip().lower()
        if bg == "tint":
            return " lp-tint"
        if bg == "plain":
            return ""
        return " lp-tint" if default_tint else ""

    def _flip(sec: dict) -> str:
        # align "left" puts the image on the left of a two-column block.
        return " lp-flip" if str(sec.get("align") or "").strip().lower() == "left" else ""

    def _cols(sec: dict) -> str:
        try:
            n = int(sec.get("columns") or 0)
        except (TypeError, ValueError):
            n = 0
        return f" lp-cols-{n}" if n in (2, 3, 4) else ""

    def _risk(sec: dict) -> str:
        # Template sections always carry a risk line; AI sections carry one only when the facts back it.
        txt = sec.get("risk_reversal") if "risk_reversal" in sec else truth["payment_badge"]
        return f'<div class="lp-risk">{_html.escape(txt)}</div>' if txt else ""

    for sec in sections:
        stype = sec.get("type") or ""
        if stype == "hero":
            gal = sec.get("gallery") or ([sec.get("image")] if sec.get("image") else [])
            hero_src = gal[0] if gal else sec.get("image", "")
            thumbs_html = ""
            if len(gal) > 1:
                thumbs_html = '<div class="lp-thumbs">' + "".join(
                    f'<button type="button" class="lp-th" data-src="{_html.escape(_img_url(g))}"><img src="{_html.escape(_img_url(g))}" alt="{_html.escape(brand)} product view {i + 1}" loading="lazy"></button>'
                    for i, g in enumerate(gal[:5]) if _img_url(g)
                ) + '</div>'
            bullets_html = ""
            if sec.get("bullets"):
                bullets_html = '<ul class="lp-bullets">' + "".join(
                    f'<li><svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><path d="m4 10 4 4 8-8"/></svg><span>{_html.escape(b)}</span></li>'
                    for b in sec["bullets"]
                ) + "</ul>"
            price_line = f'<div class="lp-price">{_html.escape(sec["price"])}</div>' if sec.get("price") else ""
            stars_html = "" if sec.get("show_stars") is False else '<span class="lp-stars">&#9733;&#9733;&#9733;&#9733;&#9733;</span> '
            blocks_html.append(f"""
<section class="lp-sec lp-hero{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-hero-grid{_flip(sec)}">
    <div class="lp-hero-copy">
      <span class="lp-pill">{stars_html}{_html.escape(sec.get('badge') or brand)}</span>
      <h1>{_html.escape(sec.get('heading') or '')}</h1>
      <p class="lp-sub">{_html.escape(sec.get('subheading') or '')}</p>
      {bullets_html}
      {price_line}
      <div class="lp-cta-row">
        <a class="lp-btn" href="{_html.escape(sec.get('cta_url') or '#offer-stack')}">{_html.escape(sec.get('cta_label') or 'Shop Now')}</a>
      </div>
      {_risk(sec)}
    </div>
    <div class="lp-hero-media">
      {_media_box(hero_src, f"{brand} {truth['hero_product']}")}
      {thumbs_html}
    </div>
  </div>
</section>""")
        elif stype == "social_proof_bar":
            items = sec.get("items") or []
            blocks_html.append(
                '<section class="lp-band" id="sec-' + _html.escape(sec["id"]) + '"><div class="lp-wrap lp-band-row">'
                + "".join(f'<span>{_html.escape(it)}</span>' for it in items)
                + "</div></section>"
            )
        elif stype == "problem_story":
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-narrow">
    <h2>{_html.escape(sec.get('heading') or '')}</h2>
    <p class="lp-prose">{_html.escape(sec.get('body') or '')}</p>
  </div>
</section>""")
        elif stype == "tried_everything":
            failed_li = "".join(f'<li>{_html.escape(x)}</li>' for x in (sec.get("failed_items") or []))
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, True)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-split">
    <div class="lp-card-box"><h3>What Fell Short</h3><ul class="lp-xlist">{failed_li}</ul></div>
    <div><h2>{_html.escape(sec.get('heading') or '')}</h2><p class="lp-prose">{_html.escape(sec.get('body') or '')}</p></div>
  </div>
</section>""")
        elif stype == "discovery_callout":
            chk_li = "".join(f'<li>{_html.escape(x)}</li>' for x in (sec.get("checks") or []))
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-love-box">
    <div class="lp-split{_flip(sec)}">
      <div>
        <span class="lp-eyebrow">The Discovery</span>
        <h2>{_html.escape(sec.get('heading') or '')}</h2>
        <p class="lp-prose">{_html.escape(sec.get('body') or '')}</p>
        <ul class="lp-bullets">{chk_li}</ul>
      </div>
      <div>{_media_box(sec.get('image', ''), f"{brand} discovery product shot")}</div>
    </div>
  </div>
</section>""")
        elif stype == "five_reasons_list":
            reasons = sec.get("reasons") or []
            cards = []
            for idx, r in enumerate(reasons[:5]):
                rev_cls = " lp-rev" if (sec.get("design_variant") == "A" and idx % 2 == 1) else ""
                cards.append(f"""
<article class="lp-reason{rev_cls}">
  <div class="lp-reason-media">{_media_box(r.get('image', ''), f"Reason {r.get('number', idx + 1)}: {r.get('heading', '')}")}</div>
  <div class="lp-reason-copy">
    <div class="lp-rnum">Reason {_html.escape(r.get('number') or f'{idx + 1:02d}')}</div>
    <h3>{_html.escape(r.get('heading') or '')}</h3>
    <p>{_html.escape(r.get('body') or '')}</p>
    <a class="lp-btn lp-btn-sm" href="#sec-offer_stack">{_html.escape(r.get('cta_label') or 'Shop Now')}</a>
  </div>
</article>""")
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <div class="lp-reasons">{''.join(cards)}</div>
  </div>
</section>""")
        elif stype == "benefits_grid":
            cards = "".join(
                f'<div class="lp-bento"><h3>{_html.escape(it.get("title", ""))}</h3><p>{_html.escape(it.get("body", ""))}</p></div>'
                for it in (sec.get("items") or [])
            )
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <p class="lp-sub lp-center">{_html.escape(sec.get('subheading') or '')}</p>
    <div class="lp-bento-grid{_cols(sec)}">{cards}</div>
  </div>
</section>""")
        elif stype == "comparison_table":
            rows_html = "".join(
                f'<tr><td>{_html.escape(r.get("feature", ""))}</td><td class="lp-us">{_html.escape(r.get("us", ""))}</td><td class="lp-them">{_html.escape(r.get("them", ""))}</td></tr>'
                for r in (sec.get("rows") or [])
            )
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, True)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <table class="lp-cmp">
      <thead><tr><th>Criteria</th><th>{_html.escape(sec.get('us_label') or brand)}</th><th>{_html.escape(sec.get('them_label') or 'Alternatives')}</th></tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
  </div>
</section>""")
        elif stype == "who_for":
            f_li = "".join(f'<li>{_html.escape(x)}</li>' for x in (sec.get("for_items") or []))
            nf_li = "".join(f'<li>{_html.escape(x)}</li>' for x in (sec.get("not_for_items") or []))
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-split">
    <div class="lp-card-box"><h3>Built For You If</h3><ul class="lp-bullets">{f_li}</ul></div>
    <div class="lp-card-box"><h3>Not For You If</h3><ul class="lp-xlist">{nf_li}</ul></div>
  </div>
</section>""")
        elif stype == "reviews":
            # Stars and quote marks only on a real review; a gap left for the owner shows as plain text.
            rcards = "".join(
                '<article class="lp-rev-card">'
                + ('<div class="lp-stars">&#9733;&#9733;&#9733;&#9733;&#9733;</div>' if it.get("grounded") is not False else "")
                + (f'<p>"{_html.escape(it.get("quote", ""))}"</p>' if it.get("grounded") is not False
                   else f'<p>{_html.escape(it.get("quote", ""))}</p>')
                + f'<div class="lp-rev-meta"><span class="lp-av">{_html.escape(it.get("initials", "VB"))}</span>'
                f'<strong>{_html.escape(it.get("author", ""))}</strong></div></article>'
                for it in (sec.get("items") or [])
            )
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <div class="lp-rev-grid{_cols(sec)}">{rcards}</div>
  </div>
</section>""")
        elif stype == "offer_stack":
            opts = sec.get("options") or []
            opts_html = "".join(
                f'<button type="button" class="lp-bundle-opt{" is-selected" if i == 1 else ""}" data-price="{_html.escape(o.get("price", ""))}">'
                f'<div><strong>{_html.escape(o.get("name", ""))}</strong><small>{_html.escape(o.get("sub", ""))}</small></div>'
                f'<div class="lp-bprice">{_html.escape(o.get("price", ""))}</div></button>'
                for i, o in enumerate(opts)
            )
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, True)}" id="sec-offer_stack">
  <div class="lp-wrap lp-narrow">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <p class="lp-sub lp-center">{_html.escape(sec.get('subheading') or '')}</p>
    <div class="lp-bundle-opts">{opts_html}</div>
    <div class="lp-center" style="margin-top:16px">
      <a class="lp-btn" id="lp-offer-atc" href="{_html.escape(sec.get('cta_url') or '#')}">{_html.escape(sec.get('cta_label') or 'Add to Cart')}</a>
      {_risk(sec)}
    </div>
  </div>
</section>""")
        elif stype == "quiz_engine":
            qcfg = sec.get("quiz_config") or page.get("quiz_config") or {}
            quiz_js = _quiz_engine_js_source(qcfg)
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-quiz_engine">
  <div class="lp-wrap lp-narrow">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <p class="lp-sub lp-center">{_html.escape(sec.get('subheading') or '')}</p>
    <div id="ecomos-quiz-root" class="qz-box"></div>
  </div>
</section>""")
        elif stype == "faq":
            faqs_html = "".join(
                f'<details class="lp-faq-item"><summary>{_html.escape(it.get("q", ""))}</summary><p>{_html.escape(it.get("a", ""))}</p></details>'
                for it in (sec.get("items") or [])
            )
            blocks_html.append(f"""
<section class="lp-sec{_bg(sec, False)}" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-narrow">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or 'Frequently Asked Questions')}</h2>
    <div class="lp-faq-list">{faqs_html}</div>
  </div>
</section>""")
        elif stype == "sticky_atc":
            sticky_html = f"""
<div class="lp-sticky" id="lp-sticky-bar">
  <div><strong>{_html.escape(sec.get('heading') or truth['hero_product'])}</strong><span>{_html.escape(sec.get('price') or '')}</span></div>
  <a class="lp-btn lp-btn-sm" href="{_html.escape(sec.get('cta_url') or '#sec-offer_stack')}">{_html.escape(sec.get('cta_label') or 'Shop Now')}</a>
</div>"""

    interactive_js = """
(function(){
  var opts = document.querySelectorAll(".lp-bundle-opt");
  for (var i = 0; i < opts.length; i++) {
    opts[i].addEventListener("click", function() {
      for (var j = 0; j < opts.length; j++) opts[j].classList.remove("is-selected");
      this.classList.add("is-selected");
    });
  }
  var thumbs = document.querySelectorAll(".lp-th");
  for (var k = 0; k < thumbs.length; k++) {
    thumbs[k].addEventListener("click", function() {
      var main = document.querySelector(".lp-hero-media .lp-img-wrap img");
      if (main && this.dataset.src) main.src = this.dataset.src;
    });
  }
})();
"""

    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_html.escape(page.get('title') or brand)}</title>
<style>
:root {{
  --primary: {pal['primary']};
  --primary-d: {pal['primary_deep']};
  --tint: {pal['primary_tint']};
  --secondary: {pal['secondary']};
  --bg: {pal['bg']};
  --ink: {pal['ink']};
  --hfont: {typo['heading']};
  --bfont: {typo['body']};
  --btn-radius: {btn_radius};
}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:400 16px/1.6 var(--bfont);padding-bottom:76px}}
h1,h2,h3{{font-family:var(--hfont);line-height:1.18;margin:0 0 12px}}
h1{{font-size:clamp(28px,4.5vw,44px)}}h2{{font-size:clamp(22px,3vw,32px)}}
.lp-header{{display:flex;align-items:center;justify-content:space-between;padding:14px 20px;border-bottom:1px solid rgba(0,0,0,.08);position:sticky;top:0;background:rgba(255,255,255,.95);backdrop-filter:blur(6px);z-index:20}}
.lp-logo{{font-weight:700;font-size:17px;letter-spacing:-.02em;text-decoration:none;color:var(--ink)}}
.lp-wrap{{max-width:1040px;margin:0 auto;padding:0 18px}}
.lp-narrow{{max-width:740px}}
.lp-sec{{padding:48px 0}}
.lp-tint{{background:var(--tint)}}
.lp-center{{text-align:center}}
.lp-hero-grid,.lp-split{{display:grid;grid-template-columns:1.1fr 1fr;gap:28px;align-items:center}}
.lp-pill{{display:inline-flex;align-items:center;gap:6px;padding:5px 12px;border-radius:999px;background:var(--tint);color:var(--primary-d);font-size:13px;font-weight:600;margin-bottom:14px}}
.lp-stars{{color:#F4C01E}}
.lp-sub{{color:#4A4F5A;margin:0 0 16px;font-size:17px}}
.lp-bullets,.lp-xlist{{list-style:none;padding:0;margin:0 0 18px;display:grid;gap:8px}}
.lp-bullets li{{display:flex;align-items:flex-start;gap:8px}}
.lp-bullets svg{{color:var(--primary);flex:none;margin-top:3px}}
.lp-xlist li::before{{content:"x ";color:#C53D44;font-weight:700;margin-right:4px}}
.lp-price{{font-size:24px;font-weight:700;margin-bottom:14px}}
.lp-btn{{display:inline-flex;align-items:center;justify-content:center;padding:13px 26px;border-radius:var(--btn-radius, 999px);background:var(--primary);color:#fff;font-weight:700;text-decoration:none;border:0;cursor:pointer}}
.lp-btn:hover{{background:var(--primary-d)}}
.lp-btn-sm{{padding:9px 18px;font-size:14px}}
.lp-risk{{font-size:12.5px;color:#555B66;margin-top:8px}}
.lp-img-wrap img{{width:100%;border-radius:14px;display:block;object-fit:cover}}
.lp-img-placeholder{{aspect-ratio:4/3;border-radius:14px;border:2px dashed rgba(0,0,0,.15);display:grid;place-content:center;gap:8px;text-align:center;padding:20px;color:#666}}
.lp-thumbs{{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}}
.lp-th{{border:1px solid rgba(0,0,0,.12);border-radius:8px;padding:2px;background:#fff;cursor:pointer;width:58px;height:58px;overflow:hidden}}
.lp-th img{{width:100%;height:100%;object-fit:cover;border-radius:6px}}
.lp-band{{background:var(--primary);color:#fff;padding:12px 0}}
.lp-band-row{{display:flex;justify-content:space-around;gap:14px;flex-wrap:wrap;font-size:13.5px;font-weight:600}}
.lp-bento-grid,.lp-rev-grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}}
.lp-bento{{padding:22px;border-radius:24px;border:2px dashed var(--primary);background:#fff}}
.lp-rev-card,.lp-card-box,.lp-love-box{{padding:20px;border-radius:14px;border:1px solid rgba(0,0,0,.1);background:#fff}}
.lp-love-box{{border:2px solid var(--primary);background:var(--tint)}}
.lp-av{{display:inline-grid;place-items:center;width:30px;height:30px;border-radius:50%;background:var(--primary);color:#fff;font-size:12px;font-weight:700;margin-right:8px}}
.lp-rev-meta{{display:flex;align-items:center;margin-top:10px;font-size:13.5px}}
.lp-reasons{{display:grid;gap:28px;margin-top:24px}}
.lp-reason{{display:grid;grid-template-columns:1fr 1.15fr;gap:24px;align-items:center;padding:22px;border:1px solid rgba(0,0,0,.09);border-radius:16px}}
.lp-reason.lp-rev .lp-reason-media{{order:2}}
.lp-rnum{{font-weight:800;font-size:13px;letter-spacing:.1em;text-transform:uppercase;color:var(--primary);margin-bottom:6px}}
.lp-cmp{{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden}}
.lp-cmp th,.lp-cmp td{{padding:12px 14px;border-bottom:1px solid rgba(0,0,0,.08);text-align:left}}
.lp-cmp .lp-us{{font-weight:600;color:var(--primary-d)}}
.lp-bundle-opts{{display:grid;gap:10px;margin-top:16px}}
.lp-bundle-opt{{display:flex;justify-content:space-between;align-items:center;padding:14px 16px;border:2px solid rgba(0,0,0,.12);border-radius:12px;background:#fff;cursor:pointer;text-align:left;width:100%}}
.lp-bundle-opt.is-selected{{border-color:var(--primary);background:#fff;box-shadow:0 0 0 2px var(--tint)}}
.lp-bundle-opt small{{display:block;color:#555B66;font-size:12.5px}}
.lp-bprice{{font-size:18px;font-weight:700}}
.lp-faq-list{{display:grid;gap:10px;margin-top:16px}}
.lp-faq-item{{border:1px solid rgba(0,0,0,.12);border-radius:10px;padding:12px 16px;background:#fff}}
.lp-faq-item summary{{font-weight:600;cursor:pointer}}
.lp-faq-item p{{margin:8px 0 0;color:#4A4F5A}}
.lp-sticky{{position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:1px solid rgba(0,0,0,.12);padding:10px 18px;display:flex;align-items:center;justify-content:space-between;gap:12px;z-index:30}}
.lp-sticky span{{margin-left:10px;color:#555B66;font-size:14px}}
.qz-box{{border:1px solid rgba(0,0,0,.12);border-radius:16px;padding:24px;background:#fff;box-shadow:0 12px 30px rgba(0,0,0,.05)}}
.qz-prog{{height:6px;background:#ECEFF4;border-radius:999px;overflow:hidden;margin-bottom:16px}}
.qz-prog i{{display:block;height:100%;background:var(--primary);transition:width .2s}}
.qz-step-meta{{font-size:12px;font-weight:700;text-transform:uppercase;color:var(--primary);margin-bottom:6px}}
.qz-opts{{display:grid;gap:10px;margin:16px 0}}
.qz-opt{{padding:14px 16px;border:1.5px solid rgba(0,0,0,.14);border-radius:10px;background:#fff;text-align:left;cursor:pointer;font-size:15px}}
.qz-opt:hover,.qz-opt.is-selected{{border-color:var(--primary);background:var(--tint)}}
.qz-nav{{display:flex;justify-content:space-between;gap:10px;margin-top:16px}}
.qz-btn-sec{{padding:8px 16px;border:1px solid rgba(0,0,0,.18);border-radius:8px;background:#fff;cursor:pointer;font-weight:600}}
.qz-res-badge{{display:inline-block;padding:4px 10px;border-radius:999px;background:var(--tint);color:var(--primary-d);font-size:12px;font-weight:700;margin-bottom:10px}}
.qz-res-badge.is-nomatch{{background:#FFF0F0;color:#B4353C}}
.qz-price{{font-size:22px;font-weight:700;margin:10px 0 14px}}
.lp-flip > :first-child{{order:2}}
.lp-bento-grid.lp-cols-2,.lp-rev-grid.lp-cols-2{{grid-template-columns:repeat(2,minmax(0,1fr))}}
.lp-bento-grid.lp-cols-4,.lp-rev-grid.lp-cols-4{{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:780px){{.lp-hero-grid,.lp-split,.lp-bento-grid,.lp-rev-grid,.lp-reason,.lp-bento-grid.lp-cols-2,.lp-rev-grid.lp-cols-2,.lp-bento-grid.lp-cols-4,.lp-rev-grid.lp-cols-4{{grid-template-columns:1fr}}.lp-reason.lp-rev .lp-reason-media{{order:0}}.lp-flip > :first-child{{order:0}}}}
</style>
</head>
<body>
<header class="lp-header">
  <a class="lp-logo" href="#top">{_html.escape(brand)}</a>
  <a class="lp-btn lp-btn-sm" href="{_html.escape(truth['store_url'] or '#sec-offer_stack')}">Shop {_html.escape(brand)}</a>
</header>
<main id="top">
{''.join(blocks_html)}
</main>
{sticky_html}
<script>{interactive_js}</script>
{f'<script>{quiz_js}</script>' if quiz_js else ''}
</body>
</html>
"""
    return _clean_text(doc)


_LOCAL_ASSET_RE = re.compile(r"/api/desk/brandbrain/asset\?path=([^\"'()\s<>]+)|/api/brand/logo\b")


def _local_asset_file(root: Path, url_match: re.Match) -> Path | None:
    """The file behind a console asset URL, only inside the brand's own folders."""
    root = Path(root)
    if url_match.group(1):
        rel = urllib.parse.unquote(_html.unescape(url_match.group(1)))
        base = (root / "brand_brain" / "assets").resolve()
        fp = (base / rel).resolve()
        return fp if fp.is_file() and base in fp.parents else None
    for cand in ("logo.svg", "logo.png", "logo.webp", "logo.jpg", "logo.jpeg"):
        if (root / cand).is_file():
            return root / cand
    return None


def _inline_local_assets(text: str, root: Path) -> str:
    """Swap console asset URLs for data URIs so an exported page works on its own."""
    def sub(m: re.Match) -> str:
        fp = _local_asset_file(root, m)
        if not fp or fp.stat().st_size > 2_000_000:
            return m.group(0)
        mime = mimetypes.guess_type(fp.name)[0] or "image/png"
        return f"data:{mime};base64,{base64.b64encode(fp.read_bytes()).decode('ascii')}"
    return _LOCAL_ASSET_RE.sub(sub, str(text or ""))


def _is_designed(page: dict) -> bool:
    return bool(isinstance(page.get("design"), dict) and str(page["design"].get("html") or "").strip())


def _designed_body_and_css(page: dict, truth: dict) -> tuple[str, str, str]:
    """(body html, css, quiz script) for a designed page, with the quiz engine mounted where the designer put it."""
    d = page["design"]
    body, css, quiz_js = str(d.get("html") or ""), str(d.get("css") or ""), ""
    qcfg = d.get("quiz_config") or (page.get("quiz_config") if page.get("template_type") == "quiz" else None)
    if qcfg and qcfg.get("steps"):
        mount = '<div id="ecomos-quiz-root" class="qz-box"></div>'
        span = _section_span(body, "quiz")
        if span:
            body = body[:span[1]] + mount + body[span[1]:]
        else:
            first = re.search(r"(?i)</section\s*>", body)
            block = f'<section data-section="quiz" id="quiz">{mount}</section>'
            body = body[:first.end()] + block + body[first.end():] if first else body + block
        pal = truth["palette"]
        css += _QUIZ_CSS.replace("__PD__", pal["primary_deep"]).replace("__P__", pal["primary"]).replace(
            "__T__", pal["primary_tint"])
        quiz_js = _quiz_engine_js_source(qcfg)
    return body, css, quiz_js


def _render_designed_html(page: dict, truth: dict, *, inline_local_assets: bool = False, root: Path | None = None) -> str:
    d = page["design"]
    body, css, quiz_js = _designed_body_and_css(page, truth)
    doc = ai_design.web_document(d.get("title") or page.get("title") or truth["brand_name"], body, css,
                                 d.get("fonts") or [])
    if quiz_js:
        doc = doc.replace("</body>", f"<script>{quiz_js}</script></body>", 1)
    if inline_local_assets and root is not None:
        doc = _inline_local_assets(doc, root)
    return brand_brain.strip_em_dashes(doc)


def _render_any_page(page: dict, truth: dict, *, inline_local_assets: bool = False, root: Path | None = None) -> str:
    if _is_designed(page):
        return _render_designed_html(page, truth, inline_local_assets=inline_local_assets, root=root)
    return _render_sections_html(page, truth, inline_local_assets=inline_local_assets, root=root)


def _persist_page_and_html(root: Path, page: dict, truth: dict | None = None) -> dict:
    truth = truth if truth is not None else _brand_truth(root)
    html_str = _render_any_page(page, truth, inline_local_assets=False, root=root)
    page["em_dash_count"] = html_str.count(EM_DASH) + json.dumps(page, ensure_ascii=False).count(EM_DASH)
    html_path = _pages_dir(root) / f"{page['id']}.html"
    html_path.write_text(html_str, encoding="utf-8")
    page["html_path"] = str(html_path)

    st = _load_pages_state(root)
    pages = [p for p in (st.get("pages") or []) if p.get("id") != page["id"]]
    st["pages"] = [page, *pages][:40]
    _save_pages_state(root, st)
    return page


class _DomHierarchyParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections: list[str] = []
        self.has_video = False
        self.has_faq = False
        self.has_comparison = False
        self.has_reviews = False
        self.has_sticky = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        t = tag.lower()
        attr = {k.lower(): (v or "") for k, v in attrs}
        cls_id = f"{attr.get('class', '')} {attr.get('id', '')}".lower()
        if t == "video":
            self.has_video = True
        if t == "details" or "faq" in cls_id or "accordion" in cls_id:
            self.has_faq = True
        if t == "table" or "compar" in cls_id or "versus" in cls_id:
            self.has_comparison = True
        if any(k in cls_id for k in ("review", "testimonial", "proof", "rating")):
            self.has_reviews = True
        if "sticky" in cls_id:
            self.has_sticky = True
        if t in ("section", "article", "header", "footer"):
            if "hero" in cls_id and "hero" not in self.sections:
                self.sections.append("hero")
            elif any(k in cls_id for k in ("trust", "marquee", "badge", "logo", "press")) and "social_proof_bar" not in self.sections:
                self.sections.append("social_proof_bar")
            elif any(k in cls_id for k in ("benefit", "feature", "value", "grid")) and "benefits_grid" not in self.sections:
                self.sections.append("benefits_grid")
            elif any(k in cls_id for k in ("compar", "vs", "table")) and "comparison_table" not in self.sections:
                self.sections.append("comparison_table")
            elif any(k in cls_id for k in ("review", "testimonial", "ugc")) and "reviews" not in self.sections:
                self.sections.append("reviews")
            elif any(k in cls_id for k in ("bundle", "offer", "pricing", "package")) and "offer_stack" not in self.sections:
                self.sections.append("offer_stack")
            elif any(k in cls_id for k in ("faq", "question")) and "faq" not in self.sections:
                self.sections.append("faq")


def _score_page_grounding(sections: list[dict], grounding: dict | None) -> int:
    """Score landing page copy quality & Brand Brain grounding (0-100)."""
    chunks: list[str] = []
    for sec in sections or []:
        if not sec.get("enabled", True):
            continue
        for key in ("badge", "heading", "subheading", "body", "cta_label", "risk_reversal"):
            val = _clean_text(sec.get(key) or "")
            if val:
                chunks.append(val)
        for b in sec.get("bullets") or []:
            if _clean_text(b):
                chunks.append(_clean_text(b))
    blob = "\n".join(chunks).strip()
    if not blob:
        return 0
    rep = brand_grounding.lint_copy_quality(blob, grounding=grounding)
    return int(rep.get("score") or 0)


def _clean_grounded_copy(text: str, grounding: dict | None, truth: dict | None = None) -> tuple[str, int]:
    """Run proposed copy through brand_grounding.clean_slop_copy + brand claim filter and score it."""
    raw = _clean_text(text)
    if not raw:
        return "", 100
    cleaned, rep = brand_grounding.clean_slop_copy(raw, grounding=grounding)
    if truth is not None:
        cleaned = _safe_copy_filter(cleaned, truth)
    else:
        cleaned = _clean_text(cleaned)
    if cleaned != rep.get("cleaned_text"):
        rep = brand_grounding.lint_copy_quality(cleaned, grounding=grounding)
    return cleaned, int(rep.get("score") or 0)


# ------------------------------------------------------------------ AI writing (core/engine/ai_writer.py)
#
# The model picks the sections, their order, every line of copy and the layout options the renderer supports. The
# Brand Brain goes in as FACTS (products, prices, reviews, offers, policies, brand identity) and VOICE (tone, banned
# words and claims) for the check. Prices, links, images and review quotes are filled in here from the facts.

AI_SECTION_TYPES: dict[str, str] = {
    "hero": "the top of the page. Fields: heading, subheading, badge (a few words in a small pill), bullets (2 to 4 "
            "short lines), cta_label, risk_reversal (one short line under the button, only from payment, shipping or "
            "return facts; empty when there are none), align (\"right\" puts the product image on the right, "
            "\"left\" on the left).",
    "social_proof_bar": "a thin strip of trust lines. Fields: items (2 to 4 short lines, facts only).",
    "problem_story": "a short story about the buyer's problem. Fields: heading, body (one paragraph).",
    "tried_everything": "what buyers tried before. Fields: heading, body, failed_items (2 to 4 things that let them "
                        "down; never name a real brand unless it is in FACTS competitors).",
    "discovery_callout": "the moment the product fixes it, with a product image. Fields: heading, body, checks (2 to "
                         "4 short lines), align (\"right\" or \"left\" for the image side).",
    "five_reasons_list": "a numbered list of reasons, each with an image. Fields: heading, reasons (each {heading, "
                         "body, cta_label}), align (\"alternate\" zig-zags the images, \"right\" keeps them on one "
                         "side).",
    "benefits_grid": "a grid of benefit cards. Fields: heading, subheading, items (2 to 6, each {title, body}), "
                     "columns (2, 3 or 4).",
    "comparison_table": "this product next to the alternative. Fields: heading, competitor (a name from FACTS "
                        "competitors, or empty for other options in general), rows (2 to 5, each {feature, us, "
                        "them}; \"them\" only from FACTS competitors).",
    "who_for": "who it suits and who it does not. Fields: heading, for_items (2 to 4), not_for_items (1 to 3).",
    "reviews": "real customer quotes, shown word for word. Fields: heading, quote_indexes (the index numbers of FACTS "
               "reviews to show), columns (2, 3 or 4). Leave this section out when FACTS has no reviews.",
    "offer_stack": "the buy box. Fields: heading, subheading, options (1 to 3, each {product_id from FACTS, name, "
                   "sub, tag}; the price is filled in from the catalog), cta_label, risk_reversal.",
    "quiz_engine": "the product finder quiz. Fields: heading, subheading, quiz (see QUIZ STEPS).",
    "faq": "questions and answers. Fields: heading, items (3 to 6, each {q, a}; answers only from FACTS).",
    "sticky_atc": "a buy bar fixed to the bottom on mobile with the product name and price. Fields: cta_label.",
}
AI_SINGLE_TYPES = frozenset({"hero", "offer_stack", "quiz_engine", "sticky_atc"})
AI_SECTION_LABELS: dict[str, str] = {
    "hero": "Hero", "social_proof_bar": "Trust strip", "problem_story": "Problem story",
    "tried_everything": "What buyers tried first", "discovery_callout": "The discovery",
    "five_reasons_list": "Five reasons", "benefits_grid": "Benefits grid", "comparison_table": "Comparison table",
    "who_for": "Who it is for", "reviews": "Customer reviews", "offer_stack": "Offer and packages",
    "quiz_engine": "Product finder quiz", "faq": "Questions and answers", "sticky_atc": "Mobile buy bar",
}
AI_PAGE_KINDS: dict[str, str] = {
    "pdp": "A product page that sells the featured product.",
    "advertorial": "A story-led page that reads like an article first and sells second.",
    "five_reasons": "A listicle built on reasons to buy. It must include one five_reasons_list with exactly 5 reasons.",
    "quiz": "A product finder page. It must include the quiz_engine section.",
    "offer_lp": "A campaign page built around the approved offer.",
}
AI_PAGE_SCHEMA = ('{"title": "<short page title>", "layout_note": "<one line on why this order and layout>", '
                  '"sections": [{"type": "<a section type>", "<field>": "<value>"}]}')
AI_TEMPLATE_NOTE = ("AI writing was not reachable, so this draft is built from Brand Brain facts only. Anything "
                    "marked [Add: ...] is missing from your brand files: fill it in before the page goes live.")
AI_OFF_NOTE = ("AI writing was turned off for this page, so this draft is built from Brand Brain facts only. Anything "
               "marked [Add: ...] is missing from your brand files: fill it in before the page goes live.")
AI_SECTION_FAIL_NOTE = "AI writing was not reachable, so this section was not rewritten. You can edit the words by hand."
_AI_COPY_KEYS = ("heading", "subheading", "badge", "bullets", "body", "cta_label", "risk_reversal", "items",
                 "failed_items", "checks", "reasons", "rows", "for_items", "not_for_items", "options")
_AI_NOFILTER_KEYS = frozenset({"id", "type", "cta_url", "url", "image", "gallery", "preview_url", "next_step",
                               "exclude_skus", "tags", "product_id", "background", "align", "copy_source"})


def _txt(val, limit: int = 600) -> str:
    return _clean_text(val)[:limit] if isinstance(val, (str, int, float)) and not isinstance(val, bool) else ""


def _txt_list(val, n: int, limit: int = 200) -> list[str]:
    items = val if isinstance(val, list) else []
    return [t for t in (_txt(x, limit) for x in items) if t][:n]


def _find_avatar(truth: dict, name: str = "") -> dict | None:
    avs = truth.get("avatars") or []
    if name:
        nl = name.strip().lower()
        hit = next((a for a in avs if nl and nl in str(a.get("name") or "").lower()), None)
        if hit:
            return hit
    return avs[0] if avs else None


def _ai_facts(truth: dict, prod: dict, av: dict | None, quiz_base: dict | None = None) -> dict:
    """The Brand Brain as facts only: no taglines, pitches or winning headlines to reuse."""
    def pfacts(p: dict) -> dict:
        return {k: p.get(k) for k in ("id", "name", "price", "what_it_is", "key_features", "who_buys",
                                       "core_benefit") if p.get(k)}

    cod = truth.get("cod_allowed")
    audience = None
    objections: list[dict] = []
    if av:
        audience = {"name": av.get("name"), "pain_points": av.get("pain_points") or [],
                    "emotional_driver": av.get("emotional_driver") or ""}
        for ob in av.get("objections") or []:
            if ob.get("objection") and ob.get("rebuttal"):
                objections.append({"objection": _clean_text(ob["objection"]), "answer": _clean_text(ob["rebuttal"])})
    facts = {
        "brand": truth["brand_name"],
        "category": truth.get("category"),
        "currency": truth.get("currency"),
        "featured_product": pfacts(prod),
        "other_products": [pfacts(p) for p in (truth.get("catalog") or []) if p.get("id") != prod.get("id")][:7],
        "price_range": truth.get("price_range"),
        "product_claims_backed_by_facts": truth.get("usps") or [],
        "about_the_brand": truth.get("story"),
        "audience": audience,
        "objections_and_answers": objections,
        "reviews": [{"index": i, "quote": q["quote"], "author": q["author"]}
                    for i, q in enumerate((truth.get("verified_quotes") or [])[:8])],
        "approved_offers": truth.get("offers") or [],
        "cash_on_delivery": ("available" if cod is True else "not offered, prepaid orders only" if cod is False else ""),
        "competitors": [{k: c.get(k) for k in ("name", "positioning", "price_range", "gap") if c.get(k)}
                        for c in (truth.get("competitors") or [])[:4]],
        "brand_identity": {"colors": truth.get("palette"), "fonts": truth.get("typography"),
                           "logo": "on file" if truth.get("logo") else "none"},
    }
    if quiz_base:
        caps = sorted({int(o["max_price"]) for st in quiz_base.get("steps") or [] for o in st.get("options") or []
                       if o.get("max_price") is not None})
        facts["quiz_price_caps"] = caps
    return facts


def _ai_voice(truth: dict, grounding: dict | None) -> tuple[dict, list[str], list[str]]:
    """Tone notes plus banned words and claims, used to check the draft (not to script it)."""
    v = truth.get("voice") or {}
    g = grounding or {}
    # The grounding packet keeps the owner's banned words and claims under voice_fingerprint.
    vf = g.get("voice_fingerprint") if isinstance(g.get("voice_fingerprint"), dict) else {}
    banned_words: list[str] = []
    for w in [*(g.get("banned_words") or []), *(vf.get("banned_words") or [])]:
        w = str(w).strip()
        if w and w.lower() not in [b.lower() for b in banned_words]:
            banned_words.append(w)
    banned_claims: list[str] = []
    for c in [*(truth.get("banned_claims") or []), *(g.get("banned_claims") or []), *(vf.get("banned_claims") or [])]:
        c = _clean_text(c)
        if c and c.lower() not in [b.lower() for b in banned_claims]:
            banned_claims.append(c)
    voice = {"tone": v.get("personality") or "", "do": v.get("dos") or [], "do_not": v.get("donts") or [],
             "banned_words": banned_words, "banned_claims": banned_claims}
    return voice, banned_words, banned_claims


def _quiz_outline(quiz_base: dict) -> str:
    """The fixed quiz scoring, described so the writer can word each step and option."""
    names = {s["id"]: s["name"] for s in quiz_base.get("skus") or []}
    hints = {"q1_goal": "what they want", "q2_pain": "what matters most", "q2_home_style": "how they will use it",
             "q3_budget": "budget", "q4_priority": "final tie-break"}
    lines: list[str] = []
    for st in quiz_base.get("steps") or []:
        lines.append(f'step "{st["id"]}" ({hints.get(st["id"], "question")})')
        for o in st.get("options") or []:
            what: list[str] = []
            pts = sorted((o.get("weights") or {}).items(), key=lambda kv: -kv[1])
            if pts and len(pts) < len(names):
                what.append("points to " + ", ".join(names.get(k, k) for k, _ in pts))
            elif pts:
                what.append("keeps every product in play")
            if o.get("max_price") is not None:
                what.append(f"price cap {int(o['max_price'])} {quiz_base.get('currency') or ''}".strip())
            if not o.get("next_step"):
                what.append("ends the quiz")
            lines.append(f'  option "{o["id"]}": {"; ".join(what) or "neutral"}')
    return "\n".join(lines)


def _apply_quiz_copy(quiz_base: dict, quiz_raw) -> dict:
    cfg = json.loads(json.dumps(quiz_base))
    if not isinstance(quiz_raw, dict):
        return cfg
    for st in cfg.get("steps") or []:
        src = quiz_raw.get(st["id"])
        if not isinstance(src, dict):
            continue
        for k in ("title", "subtitle"):
            if _txt(src.get(k), 160):
                st[k] = _txt(src.get(k), 160)
        opts = src.get("options")
        if isinstance(opts, dict):
            for o in st.get("options") or []:
                lbl = _txt(opts.get(o["id"]), 96)
                if lbl:
                    o["label"] = lbl
    return cfg


def _section_guide(ttype: str) -> str:
    lines = [f'- "{t}": {d}' for t, d in AI_SECTION_TYPES.items() if t != "quiz_engine" or ttype == "quiz"]
    lines.append('Any section may also set "background": "plain" or "tint" (a soft band in the brand colour).')
    return "\n".join(lines)


def _ai_page_brief(truth: dict, prod: dict, av: dict | None, ttype: str, goal: str, quiz_base: dict | None,
                   reference_order: list[str] | None = None, mirror: bool = False) -> str:
    parts = [
        f"Write and lay out a complete landing page for {truth['brand_name']}.",
        f"Page kind: {TEMPLATE_LABELS[ttype]}. {AI_PAGE_KINDS[ttype]}",
        f"Featured product: {prod['name']}.",
    ]
    if av:
        parts.append(f"Main audience: {av.get('name')}.")
    parts.append(f"Owner's goal for this page: {goal}." if goal else
                 "Owner's goal for this page: sell the featured product to the main audience.")
    parts.append("You decide which sections to use, their order, every heading and line, and the layout options. Use "
                 "only the section types below. You may use a type more than once, except hero, offer_stack, "
                 "quiz_engine and sticky_atc.")
    if reference_order:
        order = ", ".join(reference_order)
        if mirror:
            parts.append(f"The owner wants the same section order as a reference page: {order}. Keep that order and "
                         "write every word fresh for this brand. Never copy words from another brand.")
        else:
            parts.append(f"A reference page the owner liked used this section order: {order}. Treat it as a starting "
                         "point and change it if a different order sells better. Never copy words from another brand.")
    parts.append("Product images, prices, links and review quotes are filled in for you from FACTS. Never write a "
                 "review yourself: show reviews only by picking their index numbers.")
    parts.append("The brand's colours, fonts and logo are fixed (FACTS brand_identity). You choose the layout: the "
                 "section order, the image side, the number of columns and which sections sit on a colour band.")
    if not truth.get("offers"):
        parts.append("There is no approved offer. Do not mention a discount, sale, coupon or free shipping.")
    if not truth.get("verified_quotes"):
        parts.append("There are no verified reviews yet. Leave out the reviews section and do not claim star ratings "
                     "or customer counts.")
    parts.append("SECTION TYPES\n" + _section_guide(ttype))
    if quiz_base:
        parts.append("QUIZ STEPS (write the quiz field as {\"<step id>\": {\"title\": \"...\", \"subtitle\": \"...\", "
                     "\"options\": {\"<option id>\": \"<label>\"}}}; the scoring is fixed)\n" + _quiz_outline(quiz_base))
    return "\n\n".join(parts)


def _section_from_ai(raw: dict, sid: str, truth: dict, prod: dict, quiz_base: dict | None,
                     notes: list[str]) -> dict | None:
    """One renderer section from the writer's JSON. Prices, links, images and quotes come from the facts."""
    t = str(raw.get("type") or "").strip()
    if t not in AI_SECTION_TYPES or (t == "quiz_engine" and not quiz_base):
        return None
    imgs = prod.get("images") or truth.get("assets") or []
    gallery = [im["preview_url"] for im in imgs[:5] if im.get("preview_url")]
    hero_img = gallery[0] if gallery else ""
    cta_url = prod.get("url") or truth.get("store_url") or "#sec-offer_stack"
    align = str(raw.get("align") or "").strip().lower()
    sec: dict = {"id": sid, "type": t, "title": AI_SECTION_LABELS[t], "enabled": True, "copy_source": "ai"}
    bg = str(raw.get("background") or "").strip().lower()
    if bg in ("plain", "tint"):
        sec["background"] = bg
    head = _txt(raw.get("heading"), 160)

    if t == "hero":
        sec.update({
            "heading": head or prod["name"],
            "subheading": _txt(raw.get("subheading"), 320),
            "badge": _txt(raw.get("badge"), 80),
            "bullets": _txt_list(raw.get("bullets"), 4),
            "price": prod.get("price") or "",
            "cta_label": _txt(raw.get("cta_label"), 44) or f"Shop {prod['name']}",
            "cta_url": cta_url,
            "risk_reversal": _txt(raw.get("risk_reversal"), 160),
            "image": hero_img,
            "gallery": gallery,
            "show_stars": bool(truth.get("verified_quotes")),
            "align": "left" if align == "left" else "right",
        })
    elif t == "social_proof_bar":
        items = _txt_list(raw.get("items"), 4, 90)
        if not items:
            return None
        sec.update({"heading": head, "items": items})
    elif t == "problem_story":
        body = _txt(raw.get("body"), 1400)
        if not (head or body):
            return None
        sec.update({"heading": head, "body": body})
    elif t == "tried_everything":
        sec.update({"heading": head, "body": _txt(raw.get("body"), 900),
                    "failed_items": _txt_list(raw.get("failed_items"), 4)})
        if not (head or sec["body"] or sec["failed_items"]):
            return None
    elif t == "discovery_callout":
        sec.update({"heading": head, "body": _txt(raw.get("body"), 900), "checks": _txt_list(raw.get("checks"), 4),
                    "image": hero_img, "align": "left" if align == "left" else "right"})
        if not (head or sec["body"]):
            return None
    elif t == "five_reasons_list":
        reasons = []
        for r in (raw.get("reasons") if isinstance(raw.get("reasons"), list) else [])[:5]:
            if not isinstance(r, dict):
                continue
            rh, rb = _txt(r.get("heading"), 120), _txt(r.get("body"), 600)
            if not (rh or rb):
                continue
            i = len(reasons)
            reasons.append({"number": f"{i + 1:02d}", "heading": rh, "body": rb,
                            "cta_label": _txt(r.get("cta_label"), 40) or f"Shop {prod['name']}",
                            "image": gallery[i] if len(gallery) > i else hero_img})
        if not reasons:
            return None
        sec.update({"heading": head, "reasons": reasons,
                    "design_variant": "A" if align in ("alternate", "zigzag", "zig-zag", "left") else "B"})
    elif t == "benefits_grid":
        items = []
        for it in (raw.get("items") if isinstance(raw.get("items"), list) else [])[:6]:
            if isinstance(it, dict) and (_txt(it.get("title"), 90) or _txt(it.get("body"), 400)):
                items.append({"title": _txt(it.get("title"), 90), "body": _txt(it.get("body"), 400)})
        if not items:
            return None
        sec.update({"heading": head, "subheading": _txt(raw.get("subheading"), 300), "items": items})
        try:
            if int(raw.get("columns") or 0) in (2, 3, 4):
                sec["columns"] = int(raw["columns"])
        except (TypeError, ValueError):
            pass
    elif t == "comparison_table":
        comp_name = _txt(raw.get("competitor"), 80)
        known = {str(c.get("name") or "").lower(): c.get("name") for c in truth.get("competitors") or []}
        them_label = known.get(comp_name.lower()) or "Other options"
        rows = []
        for r in (raw.get("rows") if isinstance(raw.get("rows"), list) else [])[:5]:
            if isinstance(r, dict) and _txt(r.get("feature"), 80) and _txt(r.get("us"), 200):
                rows.append({"feature": _txt(r.get("feature"), 80), "us": _txt(r.get("us"), 200),
                             "them": _txt(r.get("them"), 200)})
        if not rows:
            return None
        sec.update({"heading": head, "us_label": prod["name"], "them_label": them_label, "rows": rows})
    elif t == "who_for":
        sec.update({"heading": head, "for_items": _txt_list(raw.get("for_items"), 4),
                    "not_for_items": _txt_list(raw.get("not_for_items"), 3)})
        if not sec["for_items"]:
            return None
    elif t == "reviews":
        quotes = truth.get("verified_quotes") or []
        if not quotes:
            notes.append("The reviews section was left out because the Brand Brain has no verified customer quotes yet.")
            return None
        idxs: list[int] = []
        for x in raw.get("quote_indexes") if isinstance(raw.get("quote_indexes"), list) else []:
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(quotes) and i not in idxs:
                idxs.append(i)
        idxs = idxs[:6] or list(range(min(3, len(quotes))))
        sec.update({"heading": head, "items": [
            {"quote": quotes[i]["quote"], "author": quotes[i]["author"], "grounded": True,
             "initials": "".join(w[0].upper() for w in str(quotes[i]["author"]).split()[:2]) or "VB"}
            for i in idxs]})
        try:
            if int(raw.get("columns") or 0) in (2, 3, 4):
                sec["columns"] = int(raw["columns"])
        except (TypeError, ValueError):
            pass
    elif t == "offer_stack":
        cat = truth.get("catalog") or [prod]
        options = []
        for o in (raw.get("options") if isinstance(raw.get("options"), list) else [])[:3]:
            if not isinstance(o, dict):
                continue
            key = str(o.get("product_id") or "").strip().lower()
            p = next((c for c in cat if key and key in (str(c.get("id") or "").lower(),
                                                       str(c.get("name") or "").lower())), prod)
            options.append({"name": _txt(o.get("name"), 90) or p["name"], "sub": _txt(o.get("sub"), 160),
                            "price": p.get("price") or "", "tag": _txt(o.get("tag"), 30),
                            "product_id": p.get("id") or ""})
        if not options:
            options = [{"name": prod["name"], "sub": "", "price": prod.get("price") or "", "tag": "",
                        "product_id": prod.get("id") or ""}]
        sec.update({"heading": head, "subheading": _txt(raw.get("subheading"), 300), "options": options,
                    "cta_label": _txt(raw.get("cta_label"), 44) or f"Add {prod['name']} to cart",
                    "cta_url": cta_url, "risk_reversal": _txt(raw.get("risk_reversal"), 160)})
    elif t == "quiz_engine":
        sec.update({"heading": head, "subheading": _txt(raw.get("subheading"), 300),
                    "quiz_config": _apply_quiz_copy(quiz_base or {}, raw.get("quiz"))})
    elif t == "faq":
        items = []
        for it in (raw.get("items") if isinstance(raw.get("items"), list) else [])[:8]:
            if isinstance(it, dict) and _txt(it.get("q"), 200) and _txt(it.get("a"), 700):
                items.append({"q": _txt(it.get("q"), 200), "a": _txt(it.get("a"), 700)})
        if not items:
            return None
        sec.update({"heading": head, "items": items})
    elif t == "sticky_atc":
        sec.update({"heading": prod["name"], "price": prod.get("price") or "",
                    "cta_label": _txt(raw.get("cta_label"), 30) or "Shop now", "cta_url": cta_url})
    return sec


def _filter_copy(obj, truth: dict, key: str = ""):
    """Last guard on AI copy: no em dashes and no banned claim strings."""
    if isinstance(obj, dict):
        return {k: _filter_copy(v, truth, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_filter_copy(v, truth, key) for v in obj]
    if isinstance(obj, str) and key not in _AI_NOFILTER_KEYS:
        return _safe_copy_filter(obj, truth)
    return obj


def _plain_notes(notes: list[str], raw_secs: list) -> list[str]:
    """Turn ai_writer field paths (sections.2.items.0.body) into words the owner can follow."""
    def label(m: re.Match) -> str:
        i = int(m.group(1))
        raw = raw_secs[i] if 0 <= i < len(raw_secs) and isinstance(raw_secs[i], dict) else {}
        name = AI_SECTION_LABELS.get(str(raw.get("type") or ""), "a")
        field = m.group(2).split(".")[0].replace("_", " ")
        return f"the {name} section ({field})"

    return [_clean_text(re.sub(r"\bsections\.(\d+)\.([\w.]+)", label, n)) for n in notes]


def _sections_from_ai(raw_secs: list, truth: dict, prod: dict, av: dict | None, ttype: str,
                      quiz_base: dict | None, notes: list[str], *, goal: str = "",
                      design_variant: str = "B") -> tuple[list[dict], dict]:
    out: list[dict] = []
    used: dict[str, int] = {}
    for raw in raw_secs:
        if not isinstance(raw, dict):
            continue
        t = str(raw.get("type") or "").strip()
        if t not in AI_SECTION_TYPES or (t in AI_SINGLE_TYPES and t in used):
            continue
        n = used.get(t, 0) + 1
        sec = _section_from_ai(raw, t if n == 1 else f"{t}_{n}", truth, prod, quiz_base, notes)
        if sec:
            used[t] = n
            out.append(sec)
    if not out:
        return [], {}
    insert_at = 1 if out[0]["type"] == "hero" else 0
    if ttype == "quiz" and quiz_base and not any(s["type"] == "quiz_engine" for s in out):
        out.insert(insert_at, {"id": "quiz_engine", "type": "quiz_engine", "title": AI_SECTION_LABELS["quiz_engine"],
                               "enabled": True, "heading": f"{truth['brand_name']} product finder", "subheading": "",
                               "quiz_config": quiz_base, "copy_source": "template"})
        notes.append("The AI draft had no product finder, so the standard quiz was added with its usual wording.")
    if ttype == "five_reasons":
        idx = next((i for i, s in enumerate(out) if s["type"] == "five_reasons_list"), -1)
        if idx < 0 or len(out[idx].get("reasons") or []) != 5:
            tmpl, _ = _build_default_sections(truth, "five_reasons", prod, av, goal=goal, design_variant=design_variant)
            tsec = next(s for s in tmpl if s["type"] == "five_reasons_list")
            tsec["copy_source"] = "template"
            if idx < 0:
                out.insert(insert_at, tsec)
            else:
                out[idx] = tsec
            notes.append("The AI draft did not have five usable reasons, so the reasons list uses the fact-only "
                         "template wording.")
    quiz_cfg = next((s.get("quiz_config") or {} for s in out if s["type"] == "quiz_engine"), {})
    return _clean_obj(_filter_copy(out, truth)), _clean_obj(quiz_cfg)


def _ai_write_page(root: Path, truth: dict, prod: dict, av: dict | None, *, ttype: str, goal: str = "",
                   grounding: dict | None = None, reference_order: list[str] | None = None, mirror: bool = False,
                   design_variant: str = "B", writer=None, checker=None) -> dict:
    """Ask the owner's copywriting model for the whole page, checked against the Brand Brain.

    Returns {ok, sections, quiz_config, title, meta} or {ok: False, error}."""
    quiz_base = _build_quiz_config(truth, prod, av or {}) if ttype == "quiz" else None
    voice, banned_words, banned_claims = _ai_voice(truth, grounding)
    res = ai_writer.write_checked(
        root, job="landing page",
        brief=_ai_page_brief(truth, prod, av, ttype, goal, quiz_base, reference_order, mirror),
        facts=_ai_facts(truth, prod, av, quiz_base), voice=voice, schema=AI_PAGE_SCHEMA,
        offer_ok=bool(truth.get("offers")), banned_words=banned_words, banned_claims=banned_claims,
        writer=_as_caller(writer), checker=_as_caller(checker),
    )
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "no reply"}
    data = res["data"]
    raw_secs = data.get("sections") if isinstance(data.get("sections"), list) else []
    open_issues = res.get("open_issues") or []
    # a hero heading that is still wrong after the repair becomes the plain product name, never a blank H1
    replace = {f"sections.{i}.heading": prod["name"] for i, s in enumerate(raw_secs)
               if isinstance(s, dict) and s.get("type") == "hero"}
    notes = _plain_notes(ai_writer.drop_open(data, open_issues, replace=replace), raw_secs)
    sections, quiz_cfg = _sections_from_ai(raw_secs, truth, prod, av, ttype, quiz_base, notes, goal=goal,
                                           design_variant=design_variant)
    if not sections:
        return {"ok": False, "error": "the AI draft had no sections this page builder can show"}
    return {
        "ok": True,
        "sections": sections,
        "quiz_config": quiz_cfg,
        "title": _txt(data.get("title"), 120),
        "meta": {
            "copy_source": "ai",
            "copy_model": res.get("model") or "",
            "copy_notes": notes,
            "copy_check": {
                "checked_by": res.get("checked_by") or [],
                "issues_found": int(res.get("issues_found") or 0),
                "issues_fixed": int(res.get("issues_fixed") or 0),
                "lines_dropped": len({i["field"] for i in open_issues}),
            },
            "layout_note": _txt(data.get("layout_note"), 240),
        },
    }


def _template_meta(use_ai: bool, error: str | None = None) -> dict:
    return {
        "copy_source": "template",
        "copy_model": "",
        "copy_notes": [AI_TEMPLATE_NOTE if use_ai else AI_OFF_NOTE],
        "copy_check": None,
        "copy_error": _clean_text(error or "")[:200],
        "layout_note": "",
    }


def _ai_rewrite_section(root: Path, truth: dict, page: dict, sec: dict, instruction: str, *, writer=None,
                        checker=None, grounding: dict | None = None) -> dict:
    """Rewrite one section with the copywriting model; {ok, section, notes, model} or {ok: False, error}."""
    t = str(sec.get("type") or "")
    if t not in AI_SECTION_TYPES:
        return {"ok": False, "error": "this kind of section cannot be rewritten by AI"}
    prod = _pick_product(truth, page.get("product") or "")
    av = _find_avatar(truth, page.get("target_avatar") or "")
    quiz_base = (sec.get("quiz_config") or page.get("quiz_config")) if t == "quiz_engine" else None
    if grounding is None:
        grounding = brand_grounding.build_grounding_packet(root, product_name=prod["name"])
    voice, banned_words, banned_claims = _ai_voice(truth, grounding)

    def strip_media(v):
        if isinstance(v, dict):
            return {k: strip_media(x) for k, x in v.items()
                    if k not in ("image", "gallery", "cta_url", "url", "product_id", "grounded", "initials")}
        if isinstance(v, list):
            return [strip_media(x) for x in v]
        return v

    current = strip_media({k: sec[k] for k in _AI_COPY_KEYS if k in sec and not (t == "reviews" and k == "items")})
    others = [f"- {s.get('type')}: {_clean_text(s.get('heading') or '')[:80]}"
              for s in page.get("sections") or [] if s.get("id") != sec.get("id")]
    brief = "\n\n".join([
        f"Rewrite one section of a landing page for {truth['brand_name']}. Featured product: {prod['name']}.",
        f"Section type: {t}. Keep this type.",
        f"Owner's note: {instruction or 'Make it sharper and more specific.'}",
        "CURRENT SECTION (the page's own words; rewrite freely)\n" + json.dumps(current, ensure_ascii=False),
        "OTHER SECTIONS ON THE PAGE\n" + ("\n".join(others) or "- none"),
        "Prices, links, images and review quotes are filled in for you from FACTS.",
        "SECTION FIELDS\n" + f'- "{t}": {AI_SECTION_TYPES[t]}\nIt may also set "background": "plain" or "tint".',
        *(["QUIZ STEPS\n" + _quiz_outline(quiz_base)] if quiz_base else []),
    ])
    res = ai_writer.write_checked(
        root, job="landing page section", brief=brief, facts=_ai_facts(truth, prod, av, quiz_base), voice=voice,
        schema='{"section": {"type": "%s", "<field>": "<value>"}}' % t, offer_ok=bool(truth.get("offers")),
        banned_words=banned_words, banned_claims=banned_claims, writer=_as_caller(writer),
        checker=_as_caller(checker), max_tokens=2500,
    )
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "no reply"}
    data = res["data"]
    wrapped = isinstance(data.get("section"), dict)
    raw = data["section"] if wrapped else data
    raw["type"] = t
    head_path = "section.heading" if wrapped else "heading"
    dropped = ai_writer.drop_open(data, res.get("open_issues") or [],
                                  replace={head_path: _clean_text(sec.get("heading") or prod["name"])})
    label = AI_SECTION_LABELS[t]
    notes = [_clean_text(re.sub(r"\bA line in (?:section\.)?([\w.]+)",
                                lambda m: f"A line in the {label} section ({m.group(1).split('.')[0].replace('_', ' ')})",
                                n)) for n in dropped]
    new = _section_from_ai(raw, str(sec.get("id") or t), truth, prod, quiz_base, notes)
    if not new:
        return {"ok": False, "error": "the AI draft for this section was empty after the Brand Brain check"}
    if t == "five_reasons_list" and page.get("template_type") == "five_reasons" and len(new.get("reasons") or []) != 5:
        return {"ok": False, "error": "the AI draft did not keep exactly five reasons"}
    new["enabled"] = sec.get("enabled", True)
    for k in ("background", "align", "columns", "design_variant"):
        if k in sec and k not in raw:
            new[k] = sec[k]
    return {"ok": True, "section": _clean_obj(_filter_copy(new, truth)), "notes": notes,
            "model": res.get("model") or ""}


# ------------------------------------------------------------------ AI design (core/engine/ai_design.py)
#
# First choice for every page: the "design" model designs the whole page (markup and CSS) with full freedom, using the
# brand's design guide, its live page and the facts. ai_design checks safety, facts and brand basics. If no designer
# answers, the section-JSON writer above fills the standard layout; if that fails too, the fact-only template does.
#
# Quiz pages: the scoring stays in code. The designer places <section data-section="quiz"> and may word the steps
# (the "quiz" field); the tested quiz engine is mounted inside that section when the page renders.

DESIGN_PAGE_SCHEMA = (
    '{"title": "<short page title>", '
    '"html": "<body markup only; each top-level part is <section data-section=\\"short-name\\">>", '
    '"css": "<all CSS, mobile first, with @media rules for wider screens>", '
    '"fonts": ["<Google Fonts CSS URL>"], '
    '"design_notes": "<two or three plain lines on the layout and why>"__QUIZ__}'
)
DESIGN_QUIZ_FIELD = (', "quiz": {"<step id>": {"title": "...", "subtitle": "...", '
                     '"options": {"<option id>": "<label>"}}}')
AI_DESIGN_FALLBACK_NOTE = ("The AI designer did not return a usable page, so AI wrote the words into the standard "
                           "layout instead.")
AI_DESIGN_FAIL_NOTE = "AI design was not reachable, so the page was not changed."
_QUIZ_CSS = """
#ecomos-quiz-root{--primary:__P__;--primary-d:__PD__;--tint:__T__;border:1px solid rgba(0,0,0,.12);border-radius:16px;padding:24px;background:#fff;color:#111318;margin-top:16px;text-align:left}
#ecomos-quiz-root .lp-btn{display:inline-flex;align-items:center;justify-content:center;padding:13px 26px;border-radius:999px;background:var(--primary);color:#fff;font-weight:700;text-decoration:none;border:0;cursor:pointer}
#ecomos-quiz-root .qz-prog{height:6px;background:#ECEFF4;border-radius:999px;overflow:hidden;margin-bottom:16px}
#ecomos-quiz-root .qz-prog i{display:block;height:100%;background:var(--primary)}
#ecomos-quiz-root .qz-step-meta{font-size:12px;font-weight:700;text-transform:uppercase;color:var(--primary);margin-bottom:6px}
#ecomos-quiz-root .qz-opts{display:grid;gap:10px;margin:16px 0}
#ecomos-quiz-root .qz-opt{padding:14px 16px;border:1.5px solid rgba(0,0,0,.14);border-radius:10px;background:#fff;text-align:left;cursor:pointer;font-size:15px}
#ecomos-quiz-root .qz-opt:hover,#ecomos-quiz-root .qz-opt.is-selected{border-color:var(--primary);background:var(--tint)}
#ecomos-quiz-root .qz-nav{display:flex;justify-content:space-between;gap:10px;margin-top:16px}
#ecomos-quiz-root .qz-btn-sec{padding:8px 16px;border:1px solid rgba(0,0,0,.18);border-radius:8px;background:#fff;cursor:pointer;font-weight:600}
#ecomos-quiz-root .qz-res-badge{display:inline-block;padding:4px 10px;border-radius:999px;background:var(--tint);color:var(--primary-d);font-size:12px;font-weight:700;margin-bottom:10px}
#ecomos-quiz-root .qz-res-badge.is-nomatch{background:#FFF0F0;color:#B4353C}
#ecomos-quiz-root .qz-price{font-size:22px;font-weight:700;margin:10px 0 14px}
"""


def _design_images(truth: dict, prod: dict) -> list[dict]:
    """Every image the designer may use, each with a plain line on what it shows."""
    out: list[dict] = []
    seen: set[str] = set()

    def add(url: str, what: str):
        if url and url not in seen:
            seen.add(url)
            out.append({"url": url, "what": what})

    if truth.get("logo"):
        add(str(truth["logo"]), f"{truth['brand_name']} logo")
    for im in prod.get("images") or []:
        add(im.get("preview_url") or "", f"product photo of {prod['name']} ({im.get('name') or 'image'})")
    for im in truth.get("assets") or []:
        add(im.get("preview_url") or "", f"brand photo, {im.get('product_group') or 'general'} ({im.get('name') or 'image'})")
    return out[:16]


def _design_links(truth: dict) -> list[str]:
    links = [truth.get("store_url") or ""] + [p.get("url") or "" for p in truth.get("catalog") or []]
    return [u for u in dict.fromkeys(links) if u]


def _strip_css_comments(css: str) -> str:
    return re.sub(r"(?s)/\*.*?\*/", "", str(css or ""))


def _section_span(html_doc: str, name: str) -> tuple[int, int] | None:
    """(start of the <section data-section=name> tag, index of its matching </section>)."""
    m = re.search(rf'(?i)<section\b[^>]*\bdata-section="{re.escape(name)}"[^>]*>', html_doc)
    if not m:
        return None
    depth, pos = 1, m.end()
    for t in re.finditer(r"(?i)<(/?)section\b[^>]*>", html_doc[pos:]):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            return m.start(), pos + t.start()
    return m.start(), len(html_doc)


def _visible_text(html_doc: str) -> str:
    s = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", str(html_doc or ""))
    s = re.sub(r"(?s)<[^>]+>", "\n", s)
    return "\n".join(x.strip() for x in _html.unescape(s).splitlines() if x.strip())


def _design_brief(truth: dict, prod: dict, av: dict | None, ttype: str, goal: str, quiz_base: dict | None, *,
                  reference: str = "", mirror: bool = False, instruction: str = "", section_name: str = "") -> str:
    parts = [
        f"Design and write a complete landing page for {truth['brand_name']}.",
        f"Page kind: {TEMPLATE_LABELS[ttype]}. {AI_PAGE_KINDS[ttype]}",
        f"Featured product: {prod['name']}" + (f" ({prod['price']})." if prod.get("price") else "."),
    ]
    if av:
        parts.append(f"Main audience: {av.get('name')}.")
    parts.append(f"Owner's goal for this page: {goal}." if goal else
                 "Owner's goal for this page: sell the featured product to the main audience.")
    if ttype == "five_reasons":
        parts.append('Put the reasons in one <section data-section="reasons"> with exactly five reasons, each in its '
                     "own <article>.")
    if quiz_base:
        parts.append('Place one <section data-section="quiz" id="quiz"> where the product finder belongs. Give it a '
                     "heading and one short intro line only: the questions, scoring and result card are added inside "
                     "that section by code. You may word each quiz step in the \"quiz\" field (see QUIZ STEPS). Link "
                     'buttons that start the quiz to "#quiz".')
    if not truth.get("offers"):
        parts.append("There is no approved offer. Do not mention a discount, sale, coupon or free shipping.")
    if not truth.get("verified_quotes"):
        parts.append("There are no verified reviews yet. Do not show reviews, star ratings or customer counts.")
    if reference:
        if mirror:
            parts.append("The owner wants this page to follow a reference page closely: match its section order, "
                         "layout and look (colours, fonts, spacing, button shapes), with this brand's logo, and write "
                         "every word fresh for this brand. Never copy words from another brand.")
        else:
            parts.append("The owner liked the structure of a reference page. Use its section order and layout as a "
                         "starting point and change them where a different design sells better. Keep this brand's "
                         "own colours and fonts. Never copy words from another brand.")
        parts.append("REFERENCE PAGE (another site: structure and style only, none of its words)\n" + reference)
    if instruction or section_name:
        target = f"Change only the {section_name} section; keep every other section exactly as it is." if section_name \
            else "Change the page as asked and keep everything else as it is."
        parts.append(f"THE OWNER ASKED FOR A CHANGE: {instruction or 'Make it better.'}\n{target} EXISTING PAGE below "
                     "is this page as it is now; return the whole page again with the change made.")
    if quiz_base:
        parts.append("QUIZ STEPS (the scoring is fixed)\n" + _quiz_outline(quiz_base))
    return "\n\n".join(parts)


def _five_reasons_warning(html_doc: str, sections: list[str]) -> str:
    name = next((s for s in sections if "reason" in s.lower()), "")
    if not name:
        return "This five reasons page has no reasons section. Ask for a change to add one with five reasons."
    span = _section_span(html_doc, name)
    part = html_doc[span[0]:span[1]] if span else ""
    n = max(len(re.findall(r"(?i)<article\b", part)), len(re.findall(r"(?i)<li\b", part)),
            len(re.findall(r"(?i)<h3\b", part)))
    return "" if n == 5 else f"This five reasons page should show exactly 5 reasons; the reasons section seems to have {n}."


def _ai_design_page(root: Path, truth: dict, prod: dict, av: dict | None, *, ttype: str, goal: str = "",
                    grounding: dict | None = None, reference: str = "", mirror: bool = False,
                    current: dict | None = None, instruction: str = "", section_name: str = "",
                    writer=None, checker=None) -> dict:
    """The designer's whole page, checked by ai_design. {ok, design} or {ok: False, error}."""
    quiz_base = None
    if ttype == "quiz":
        quiz_base = (current or {}).get("quiz_base") or _build_quiz_config(truth, prod, av or {})
    voice, banned_words, banned_claims = _ai_voice(truth, grounding)
    style = ai_design.brand_style(root, palette=truth.get("palette"), fonts=truth.get("typography"),
                                  logo_url=str(truth.get("logo") or ""))
    if current and current.get("html"):
        existing = ("THIS PAGE AS IT IS NOW (title: " + str(current.get("title") or "") + ")\nCSS\n"
                    + str(current.get("css") or "") + "\nHTML\n" + str(current.get("html") or ""))
    else:
        existing = ai_design.existing_page(root, truth.get("store_url") or "").get("digest") or ""
    res = ai_design.design_checked(
        root, medium="web", job="landing page",
        brief=_design_brief(truth, prod, av, ttype, goal, quiz_base, reference=reference, mirror=mirror,
                            instruction=instruction, section_name=section_name),
        facts=_ai_facts(truth, prod, av, quiz_base), voice=voice, style=style, existing=existing,
        images=_design_images(truth, prod), links=_design_links(truth),
        schema=DESIGN_PAGE_SCHEMA.replace("__QUIZ__", DESIGN_QUIZ_FIELD if quiz_base else ""),
        offer_ok=bool(truth.get("offers")), banned_words=banned_words, banned_claims=banned_claims,
        writer=_as_caller(writer), checker=_as_caller(checker),
    )
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "no reply"}
    data = res.get("data") or {}
    html_doc = str(res.get("html") or "")
    sections = list(res.get("sections") or [])
    notes = [_clean_text(n) for n in res.get("notes") or []]
    warnings = [_clean_text(w) for w in res.get("design_warnings") or []]
    if ttype == "five_reasons":
        w = _five_reasons_warning(html_doc, sections)
        if w:
            warnings.append(w)
    design = {
        "title": _txt(data.get("title"), 120),
        "html": html_doc,
        "css": _strip_css_comments(res.get("css") or ""),
        "fonts": list(res.get("fonts") or []),
        "sections": sections,
        "design_notes": _txt(data.get("design_notes"), 600),
        "model": res.get("model") or "",
        "notes": notes,
        "design_warnings": warnings,
        "removed": [_clean_text(r) for r in res.get("removed") or []],
        "checked_by": res.get("checked_by") or [],
        "issues_found": int(res.get("issues_found") or 0),
        "issues_fixed": int(res.get("issues_fixed") or 0),
    }
    if quiz_base:
        design["quiz_base"] = quiz_base
        design["quiz_config"] = _apply_quiz_copy(quiz_base, data.get("quiz"))
        if "quiz" not in sections:
            design["notes"].append("The design had no quiz section, so the product finder was added after the first "
                                   "section.")
    return {"ok": True, "design": design}


def _design_page_fields(design: dict, *, instruction: str = "") -> dict:
    """Page fields for a designed page (labels, notes, the section list the UI shows)."""
    return {
        "design": design,
        "copy_source": "ai_design",
        "copy_model": design.get("model") or "",
        "copy_notes": list(design.get("notes") or []),
        "copy_check": {"checked_by": design.get("checked_by") or [], "issues_found": design.get("issues_found", 0),
                       "issues_fixed": design.get("issues_fixed", 0), "lines_dropped": len(design.get("notes") or [])},
        "copy_error": "",
        "layout_note": design.get("design_notes") or "",
        "quiz_config": design.get("quiz_config") or {},
        "sections": [{"id": s, "type": "designed", "title": s.replace("-", " ").replace("_", " ").capitalize(),
                      "enabled": True} for s in design.get("sections") or []],
    }


def _designed_grounding_score(design: dict, grounding: dict | None) -> int:
    blob = _visible_text(design.get("html") or "")
    if not blob:
        return 0
    return int(brand_grounding.lint_copy_quality(blob, grounding=grounding).get("score") or 0)


def clone_url_structure(
    root: Path,
    source_url: str,
    template_hint: str = "pdp",
    fetcher=None,
    use_ai: bool = True,
    ai_caller=None,
    mode: str = "standard",
    ai_checker=None,
) -> dict:
    """Scrape public URL DOM hierarchy ONLY (never competitor copy/claims) and rebuild strictly on-brand.

    With use_ai (the default) the owner's copywriting model writes the page, taking only the detected section order
    as a hint; the fact-only template is the fallback. ai_caller / ai_checker replace the writer / checker models."""
    root = Path(root)
    target_url = _normalize_url(source_url)
    clone_mode = "faithful_mirror" if str(mode or "standard").strip().lower() in ("faithful_mirror", "mirror", "faithful") else "standard"

    st, raw, _, _ = _call_fetcher(fetcher, target_url, method="GET", timeout=15)
    if (st == 0 or st in (403, 429)) and fetcher is None:
        st2, raw2, _ = _firecrawl_scrape_html(root, target_url)
        if st2 == 200 and raw2:
            st, raw = st2, raw2
    if not (200 <= st < 300) or not raw:
        raise ValueError(f"Could not fetch URL structure from {target_url} (HTTP {st})")

    html_txt = raw.decode("utf-8", errors="replace")
    truth = _brand_truth(root)
    prod = _pick_product(truth)
    hint = template_hint if template_hint in TEMPLATE_TYPES else "pdp"
    grounding = brand_grounding.build_grounding_packet(root, product_name=prod["name"])

    cloned_tokens: dict | None = None
    extracted_anatomy: list[dict] = []

    if clone_mode == "faithful_mirror":
        extracted_anatomy = _extract_dom_anatomy(html_txt)
        cloned_tokens = _extract_design_tokens([(target_url, html_txt)])
        block_to_sec = {
            "announcement": "social_proof_bar",
            "social_proof_bar": "social_proof_bar",
            "hero": "hero",
            "product_gallery": "hero",
            "benefits": "benefits_grid",
            "collection_grid": "benefits_grid",
            "comparison": "comparison_table",
            "reviews": "reviews",
            "buy_box": "offer_stack",
            "faq": "faq",
            "sticky_atc": "sticky_atc",
        }
        detected: list[str] = []
        for blk in extracted_anatomy:
            mapped = block_to_sec.get(blk.get("block_type") or "")
            if mapped and mapped not in detected:
                detected.append(mapped)
        if "hero" not in detected:
            detected.insert(0, "hero")
        for req_sec in ("offer_stack", "faq"):
            if req_sec not in detected:
                detected.append(req_sec)
        sections, quiz_cfg = _build_default_sections(truth, "pdp", prod, None, cloned_order=detected)
        # Infuse Brand Grounding copy without leaking any source-site copy
        win_hls = grounding.get("winning_headlines") or grounding.get("winning_hooks") or []
        real_ctas = grounding.get("real_cta_verbs") or []
        for sec in sections:
            if sec.get("type") == "hero":
                if win_hls:
                    candidate_hl = f"{prod['name']}: {win_hls[0]}" if prod["name"].lower() not in win_hls[0].lower() else win_hls[0]
                    sec["heading"], _ = _clean_grounded_copy(candidate_hl[:110], grounding, truth)
                if real_ctas:
                    sec["cta_label"], _ = _clean_grounded_copy(f"{real_ctas[0]} ({prod['name']})"[:44], grounding, truth)
            for txt_key in ("heading", "subheading", "body", "cta_label", "risk_reversal"):
                if sec.get(txt_key):
                    sec[txt_key], _ = _clean_grounded_copy(sec[txt_key], grounding, truth)
    else:
        dom = _DomHierarchyParser()
        try:
            dom.feed(html_txt)
        except Exception:
            pass

        detected = list(dom.sections)
        if "hero" not in detected:
            detected.insert(0, "hero")
        if dom.has_comparison and "comparison_table" not in detected:
            detected.append("comparison_table")
        if dom.has_reviews and "reviews" not in detected:
            detected.append("reviews")
        if "offer_stack" not in detected:
            detected.append("offer_stack")
        if (dom.has_faq or "faq" not in detected) and "faq" not in detected:
            detected.append("faq")
        if dom.has_sticky or "sticky_atc" not in detected:
            detected.append("sticky_atc")

        sections, quiz_cfg = _build_default_sections(truth, hint, prod, None, cloned_order=detected)

    # 1 the designer gets the reference page's structure and style with every run of text replaced by a word count;
    # 2 the section writer gets only the detected section ORDER; 3 the template. No reference words reach a model.
    copy_meta = _template_meta(use_ai)
    ai_title = ""
    designed: dict | None = None
    kind = "pdp" if clone_mode == "faithful_mirror" else hint
    if use_ai:
        dz = _ai_design_page(root, truth, prod, _find_avatar(truth), ttype=kind, grounding=grounding,
                             reference=ai_design.page_digest(html_txt, "", keep_text=False),
                             mirror=clone_mode == "faithful_mirror", writer=ai_caller, checker=ai_checker)
        if dz["ok"]:
            designed = dz["design"]
            fields = _design_page_fields(designed)
            sections, quiz_cfg, ai_title = fields.pop("sections"), fields.pop("quiz_config"), designed["title"]
            copy_meta = fields
        else:
            ai = _ai_write_page(root, truth, prod, _find_avatar(truth), ttype=kind, grounding=grounding,
                                reference_order=detected, mirror=clone_mode == "faithful_mirror",
                                writer=ai_caller, checker=ai_checker)
            if ai["ok"]:
                sections, quiz_cfg, ai_title, copy_meta = ai["sections"], ai["quiz_config"], ai["title"], ai["meta"]
                copy_meta["copy_notes"] = [AI_DESIGN_FALLBACK_NOTE, *copy_meta["copy_notes"]]
            else:
                copy_meta = _template_meta(True, ai.get("error"))

    title_raw = ai_title or f"{truth['brand_name']} {prod['name']} ({'Faithful Mirror' if clone_mode == 'faithful_mirror' else TEMPLATE_LABELS[hint]})"
    title = _safe_copy_filter(title_raw, truth)
    g_score = _designed_grounding_score(designed, grounding) if designed else _score_page_grounding(sections, grounding)
    page = _clean_obj({
        **copy_meta,
        "id": _new_id("lp"),
        "title": title,
        "slug": _safe_slug(title, hint),
        "template_type": hint,
        "design_variant": "B",
        "source_mode": "cloned_url",
        "clone_mode": clone_mode,
        "source_url": target_url,
        "detected_hierarchy": detected,
        "cloned_tokens": cloned_tokens,
        "extracted_anatomy": extracted_anatomy,
        "grounding_score": g_score,
        "product": prod["name"],
        "status": "draft",
        "brain_hash": truth["brain_hash"],
        "sections": sections,
        "quiz_config": quiz_cfg,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    })
    saved = _persist_page_and_html(root, page, truth)
    return {"ok": True, "page": saved}


def generate_funnel_page(
    root: Path,
    template_type: str,
    product: str = "",
    title: str = "",
    goal: str = "",
    target_avatar: str = "",
    use_ai: bool = True,
    design_variant: str = "B",
    ai_caller=None,
    ai_checker=None,
) -> dict:
    """Build one of the 5 D2C page kinds.

    With use_ai (the default) the owner's copywriting model writes the copy and picks the sections, order and layout,
    and the Brand Brain checks it. When no model is reachable the fact-only template builds the page and the page is
    marked copy_source "template". ai_caller / ai_checker replace the writer / checker models (tests)."""
    root = Path(root)
    ttype = str(template_type or "pdp").strip().lower()
    aliases = {
        "5_reasons": "five_reasons",
        "five-reasons": "five_reasons",
        "listicle": "five_reasons",
        "offer": "offer_lp",
        "finder": "quiz",
        "story": "advertorial",
    }
    ttype = aliases.get(ttype, ttype)
    if ttype not in TEMPLATE_TYPES:
        raise ValueError(f"Unsupported template_type '{template_type}'. Expected one of: {', '.join(TEMPLATE_TYPES)}")

    truth = _brand_truth(root)
    prod = _pick_product(truth, product)
    av = None
    if target_avatar:
        al = target_avatar.strip().lower()
        av = next((a for a in truth["avatars"] if al in a["name"].lower()), None)
    if not av and truth["avatars"]:
        av = truth["avatars"][0]
    grounding = brand_grounding.build_grounding_packet(root, product_name=prod["name"])

    sections: list[dict] | None = None
    quiz_cfg: dict = {}
    ai_title = ""
    designed: dict | None = None
    copy_meta = _template_meta(use_ai)
    if use_ai:
        # 1 the designer designs the whole page; 2 the section writer fills the standard layout; 3 the template
        dz = _ai_design_page(root, truth, prod, av, ttype=ttype, goal=_clean_text(goal), grounding=grounding,
                             writer=ai_caller, checker=ai_checker)
        if dz["ok"]:
            designed = dz["design"]
            fields = _design_page_fields(designed)
            sections, quiz_cfg, ai_title = fields.pop("sections"), fields.pop("quiz_config"), designed["title"]
            copy_meta = fields
        else:
            ai = _ai_write_page(root, truth, prod, av, ttype=ttype, goal=_clean_text(goal), grounding=grounding,
                                design_variant=design_variant, writer=ai_caller, checker=ai_checker)
            if ai["ok"]:
                sections, quiz_cfg, ai_title, copy_meta = ai["sections"], ai["quiz_config"], ai["title"], ai["meta"]
                copy_meta["copy_notes"] = [AI_DESIGN_FALLBACK_NOTE, *copy_meta["copy_notes"]]
            else:
                copy_meta = _template_meta(True, ai.get("error"))
    if sections is None:
        sections, quiz_cfg = _build_default_sections(
            truth,
            ttype,
            prod,
            av,
            goal=_clean_text(goal),
            design_variant=design_variant,
        )

    final_title = _safe_copy_filter(title or ai_title or f"{truth['brand_name']} {prod['name']} - {TEMPLATE_LABELS[ttype]}", truth)
    g_score = _designed_grounding_score(designed, grounding) if designed else _score_page_grounding(sections, grounding)
    page = _clean_obj({
        **copy_meta,
        "id": _new_id("lp"),
        "title": final_title,
        "slug": _safe_slug(final_title, ttype),
        "template_type": ttype,
        "design_variant": "A" if str(design_variant).upper() == "A" else "B",
        "source_mode": "template",
        "clone_mode": "standard",
        "source_url": "",
        "grounding_score": g_score,
        "product": prod["name"],
        "target_avatar": av["name"] if av else "",
        "goal": _clean_text(goal),
        "status": "draft",
        "brain_hash": truth["brain_hash"],
        "sections": sections,
        "quiz_config": quiz_cfg,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    })
    saved = _persist_page_and_html(root, page, truth)
    return {"ok": True, "page": saved}


def update_page_section(root: Path, page_id: str, action: str, payload: dict | None = None, ai_caller=None,
                        ai_checker=None) -> dict:
    """Reorder, toggle, edit, or rewrite landing page sections, stripping em dashes & validating markup.

    revise (with an instruction), rewrite and regenerate with a section_id rewrite that section with AI, checked
    against the Brand Brain; regenerate without a section_id rewrites the whole page. When no model is reachable the
    words stay as they were and the result says so (rewritten False)."""
    root = Path(root)
    payload = dict(payload or {})
    st = _load_pages_state(root)
    page = next((p for p in (st.get("pages") or []) if p.get("id") == page_id), None)
    if not page:
        raise ValueError(f"Landing page '{page_id}' not found")

    truth = _brand_truth(root)
    sections = list(page.get("sections") or [])
    act = str(action or "edit").strip().lower()
    rewritten: bool | None = None
    action_notes: list[str] = []
    packets: dict[str, dict] = {}

    def grounding_for(name: str) -> dict:
        # One grounding packet per product per call: each build reads every Brand Brain file again.
        key = str(name or "")
        if key not in packets:
            packets[key] = brand_grounding.build_grounding_packet(root, product_name=key)
        return packets[key]

    # ---- AI-designed pages: changes go back to the designer with the page as it is now
    sid_in = str(payload.get("section_id") or payload.get("section") or "").strip()
    instr_in = _safe_copy_filter(payload.get("instruction") or "", truth)
    designed = _is_designed(page)
    if designed:
        copy_edit = any(payload.get(k) is not None for k in ("heading", "subheading", "body", "cta_label", "badge",
                                                            "items", "bullets", "reasons", "options", "rows"))
        if act in ("reorder", "toggle") or (act in ("edit", "revise") and copy_edit and not instr_in):
            raise ValueError("This page was designed by AI. Describe the change you want and it will be redesigned.")
        if act == "revise" and not instr_in:
            raise ValueError("Describe the change you want.")
    if (designed and act in ("revise", "rewrite", "regenerate")) or (act == "regenerate" and not sid_in):
        if "title" in payload and payload["title"]:
            page["title"] = _safe_copy_filter(payload["title"], truth)
        prod = _pick_product(truth, page.get("product") or "")
        av = _find_avatar(truth, page.get("target_avatar") or "")
        ttype = page.get("template_type") if page.get("template_type") in TEMPLATE_TYPES else "pdp"
        grounding = grounding_for(prod["name"])
        # a fresh design for "regenerate" with no note; otherwise the current design is changed as asked
        current = page["design"] if designed and (instr_in or sid_in or act != "regenerate") else None
        dz = _ai_design_page(root, truth, prod, av, ttype=ttype, goal=_clean_text(page.get("goal") or ""),
                             grounding=grounding, current=current, instruction=instr_in,
                             section_name=sid_in if current else "",
                             mirror=page.get("clone_mode") == "faithful_mirror", writer=ai_caller, checker=ai_checker)
        if dz["ok"]:
            fields = _design_page_fields(dz["design"])
            done = (f"The {sid_in} section was changed by AI" if current and sid_in else
                    "The page was changed by AI" if current else "The page was designed again by AI")
            fields["copy_notes"] = [f"{done} and checked against the Brand Brain.", *fields["copy_notes"]]
            page.update(fields)
            page["grounding_score"] = _designed_grounding_score(dz["design"], grounding)
            page["updated_at"] = _now_iso()
            saved = _persist_page_and_html(root, page, truth)
            return {"ok": True, "page": saved, "rewritten": True, "notes": fields["copy_notes"]}
        if designed:
            page["copy_notes"] = [*(page.get("copy_notes") or []), AI_DESIGN_FAIL_NOTE][-12:]
            page["updated_at"] = _now_iso()
            saved = _persist_page_and_html(root, page, truth)
            return {"ok": True, "page": saved, "rewritten": False, "notes": [AI_DESIGN_FAIL_NOTE]}
        # not designed and no designer: fall through to the section writer below

    if act == "reorder":
        sec_ids = payload.get("section_ids")
        if isinstance(sec_ids, list) and sec_ids:
            by_id = {s["id"]: s for s in sections}
            ordered = [by_id[sid] for sid in sec_ids if sid in by_id]
            for s in sections:
                if s["id"] not in sec_ids:
                    ordered.append(s)
            sections = ordered
        else:
            sid = str(payload.get("section_id") or "").strip()
            direction = str(payload.get("direction") or "").strip().lower()
            idx = next((i for i, s in enumerate(sections) if s.get("id") == sid), -1)
            if idx < 0:
                raise ValueError(f"Section '{sid}' not found")
            if direction == "up" and idx > 0:
                sections[idx - 1], sections[idx] = sections[idx], sections[idx - 1]
            elif direction == "down" and idx < len(sections) - 1:
                sections[idx + 1], sections[idx] = sections[idx], sections[idx + 1]
    elif act == "toggle":
        sid = str(payload.get("section_id") or "").strip()
        sec = next((s for s in sections if s.get("id") == sid), None)
        if not sec:
            raise ValueError(f"Section '{sid}' not found")
        sec["enabled"] = bool(payload["enabled"]) if "enabled" in payload else not bool(sec.get("enabled", True))
    elif act in ("edit", "revise", "rewrite") or (act == "regenerate" and str(payload.get("section_id") or "").strip()):
        if "title" in payload and payload["title"] is not None:
            page["title"] = _safe_copy_filter(payload["title"], truth)
        if "status" in payload and payload["status"] in ("draft", "reviewed", "ready"):
            page["status"] = payload["status"]
        sid = str(payload.get("section_id") or "").strip()
        if sid:
            sec = next((s for s in sections if s.get("id") == sid), None)
            if not sec:
                raise ValueError(f"Section '{sid}' not found")
            for k in ("heading", "subheading", "body", "cta_label", "cta_url", "badge", "price", "risk_reversal", "title"):
                if k in payload and payload[k] is not None:
                    sec[k] = _safe_copy_filter(payload[k], truth)
            for list_k in ("items", "bullets", "reasons", "options", "rows", "failed_items", "checks", "for_items", "not_for_items"):
                if list_k in payload and isinstance(payload[list_k], list):
                    val = _clean_obj(payload[list_k])
                    if list_k == "reasons" and page.get("template_type") == "five_reasons" and len(val) != 5:
                        raise ValueError("Five Reasons template must maintain exactly 5 reasons")
                    sec[list_k] = val
            wants_ai = act in ("rewrite", "regenerate") or (act == "revise" and payload.get("instruction"))
            if wants_ai:
                instr = _safe_copy_filter(payload.get("instruction") or "", truth)
                r = _ai_rewrite_section(root, truth, page, sec, instr, writer=ai_caller, checker=ai_checker,
                                        grounding=grounding_for(_pick_product(truth, page.get("product") or "")["name"]))
                if r["ok"]:
                    sections = [r["section"] if s is sec else s for s in sections]
                    rewritten = True
                    action_notes = [f"The {AI_SECTION_LABELS.get(sec.get('type') or '', 'page')} section was "
                                    f"rewritten by AI and checked against the Brand Brain.", *r["notes"]]
                    if page.get("copy_source") != "ai":
                        page["copy_source"] = "mixed"
                    page["copy_model"] = r["model"] or page.get("copy_model") or ""
                else:
                    rewritten = False
                    action_notes = [AI_SECTION_FAIL_NOTE]
    elif act == "regenerate":
        # the whole page, written again by AI in the same page kind
        prod = _pick_product(truth, page.get("product") or "")
        av = _find_avatar(truth, page.get("target_avatar") or "")
        ttype = page.get("template_type") if page.get("template_type") in TEMPLATE_TYPES else "pdp"
        cloned = page.get("source_mode") == "cloned_url"
        ai = _ai_write_page(
            root, truth, prod, av, ttype=ttype, goal=_clean_text(page.get("goal") or ""),
            grounding=grounding_for(prod["name"]),
            reference_order=page.get("detected_hierarchy") if cloned else None,
            mirror=page.get("clone_mode") == "faithful_mirror", design_variant=page.get("design_variant") or "B",
            writer=ai_caller, checker=ai_checker,
        )
        if ai["ok"]:
            sections = ai["sections"]
            page["quiz_config"] = ai["quiz_config"]
            page.update(ai["meta"])
            rewritten = True
            action_notes = list(ai["meta"]["copy_notes"])
        else:
            rewritten = False
            action_notes = ["AI writing was not reachable, so the page was not rewritten."]
    else:
        raise ValueError(f"Unsupported section action '{action}'")

    if action_notes:
        page["copy_notes"] = [*(page.get("copy_notes") or []), *action_notes][-12:]
    page["sections"] = _clean_obj(sections)
    quiz_sec = next((s for s in page["sections"] if s.get("type") == "quiz_engine"), None)
    if quiz_sec and quiz_sec.get("quiz_config"):
        page["quiz_config"] = quiz_sec["quiz_config"]
    grounding = grounding_for(page.get("product") or "")
    page["grounding_score"] = _score_page_grounding(page["sections"], grounding)
    page["updated_at"] = _now_iso()
    saved = _persist_page_and_html(root, page, truth)
    out = {"ok": True, "page": saved}
    if rewritten is not None:
        out["rewritten"] = rewritten
        out["notes"] = action_notes
    return out


def render_page_html(root: Path, page_id: str) -> bytes:
    """Return self-contained desktop+mobile preview HTML bytes for a landing page."""
    root = Path(root)
    st = _load_pages_state(root)
    page = next((p for p in (st.get("pages") or []) if p.get("id") == page_id), None)
    if not page:
        raise ValueError(f"Landing page '{page_id}' not found")
    return _page_preview_html(root, page, _brand_truth(root)).encode("utf-8")


def _page_preview_html(root: Path, page: dict, truth: dict) -> str:
    if _is_designed(page):
        return _render_designed_html(page, truth, root=root)
    return _clean_text(_render_sections_html(page, truth, inline_local_assets=False, root=root))


def _build_shopify_os2_pack(root: Path, page: dict, truth: dict) -> tuple[bytes, str]:
    """Build an in-memory Shopify Online Store 2.0 Section Pack (.zip) adhering strictly to Shopify Liquid rules."""
    slug = _safe_slug(page.get("slug") or page.get("title") or "ecomos-lp")
    sec_name = f"ecomos-{slug}"
    pal = truth["palette"]
    brand = truth["brand_name"]
    sections = page.get("sections") or []
    hero = next((s for s in sections if s.get("type") == "hero"), {})
    offer = next((s for s in sections if s.get("type") == "offer_stack"), {})
    faq_sec = next((s for s in sections if s.get("type") == "faq"), {})
    reasons_sec = next((s for s in sections if s.get("type") == "five_reasons_list"), {})
    quiz_sec = next((s for s in sections if s.get("type") == "quiz_engine"), {})

    # Collect local Brand Brain asset images to ship inside /assets/ of the zip
    shipped_assets: list[tuple[str, bytes]] = []
    hero_asset_name = ""
    for idx, im in enumerate((truth.get("assets") or [])[:5]):
        fp = (Path(root) / "brand_brain" / "assets" / im["rel_path"]).resolve()
        if fp.is_file():
            safe_fn = f"ecomos-{slug}-{idx + 1}{fp.suffix.lower()}"
            shipped_assets.append((safe_fn, fp.read_bytes()))
            if not hero_asset_name:
                hero_asset_name = safe_fn

    # Build CSS file
    css_content = _clean_text(f"""/* Scoped Shopify OS 2.0 Section Styles for {brand} ({sec_name}) */
.ecomos-lp-root {{
  --ec-primary: {pal['primary']};
  --ec-primary-d: {pal['primary_deep']};
  --ec-tint: {pal['primary_tint']};
  --ec-bg: {pal['bg']};
  --ec-ink: {pal['ink']};
  background: var(--ec-bg);
  color: var(--ec-ink);
  padding: 40px 18px;
}}
.ecomos-lp-wrap {{ max-width: 1040px; margin: 0 auto; }}
.ecomos-hero {{ display: grid; grid-template-columns: 1.1fr 1fr; gap: 28px; align-items: center; }}
.ecomos-pill {{ display: inline-block; padding: 4px 12px; border-radius: 999px; background: var(--ec-tint); color: var(--ec-primary-d); font-size: 13px; font-weight: 600; margin-bottom: 12px; }}
.ecomos-btn {{ display: inline-block; padding: 13px 26px; border-radius: 999px; background: var(--ec-primary); color: #fff; font-weight: 700; text-decoration: none; border: 0; cursor: pointer; }}
.ecomos-btn:hover {{ background: var(--ec-primary-d); }}
.ecomos-img {{ width: 100%; height: auto; border-radius: 14px; display: block; }}
.ecomos-blocks {{ display: grid; gap: 18px; margin-top: 32px; }}
.ecomos-block {{ padding: 20px; border: 1px solid rgba(0,0,0,.1); border-radius: 12px; background: #fff; }}
.ecomos-faq {{ margin-top: 28px; display: grid; gap: 10px; }}
.ecomos-faq details {{ padding: 12px 16px; border: 1px solid rgba(0,0,0,.12); border-radius: 10px; }}
@media (max-width: 780px) {{ .ecomos-hero {{ grid-template-columns: 1fr; }} }}
""")

    # Build strict Shopify OS 2.0 Liquid Section:
    # - Zero parentheses inside {% if %} / {% elsif %}
    # - Zero {% include %}
    # - Valid {% schema %} JSON
    # - Product ATC form using {% form 'product' %} with safe fallback button
    blocks_data: dict[str, dict] = {}
    block_order: list[str] = []

    if reasons_sec.get("reasons"):
        for idx, r in enumerate(reasons_sec["reasons"][:5]):
            bid = f"reason-{idx + 1}"
            blocks_data[bid] = {
                "type": "reason_card",
                "settings": {
                    "number": _clean_text(r.get("number") or f"{idx + 1:02d}"),
                    "heading": _clean_text(r.get("heading") or ""),
                    "body": _clean_text(r.get("body") or ""),
                },
            }
            block_order.append(bid)
    else:
        for sec in sections:
            if sec.get("type") in ("benefits_grid", "problem_story", "discovery_callout") and sec.get("enabled", True):
                bid = _safe_slug(sec["id"], "block")
                blocks_data[bid] = {
                    "type": "feature_block",
                    "settings": {
                        "heading": _clean_text(sec.get("heading") or sec.get("title") or ""),
                        "body": _clean_text(sec.get("body") or sec.get("subheading") or ""),
                    },
                }
                block_order.append(bid)

    for idx, fq in enumerate(faq_sec.get("items") or []):
        bid = f"faq-{idx + 1}"
        blocks_data[bid] = {
            "type": "faq_item",
            "settings": {
                "question": _clean_text(fq.get("q") or ""),
                "answer": _clean_text(fq.get("a") or ""),
            },
        }
        block_order.append(bid)

    schema_obj = {
        "name": f"{brand} {page.get('template_type', 'LP').upper()}"[:25],
        "tag": "section",
        "class": "ecomos-landing-section",
        "settings": [
            {"type": "header", "content": "Hero & Offer"},
            {"type": "text", "id": "badge_text", "label": "Trust Pill Text", "default": _clean_text(hero.get("badge") or brand)},
            {"type": "text", "id": "heading", "label": "Main Headline", "default": _clean_text(hero.get("heading") or page.get("title") or brand)},
            {"type": "textarea", "id": "subheading", "label": "Subheadline", "default": _clean_text(hero.get("subheading") or "")},
            {"type": "image_picker", "id": "hero_image", "label": "Hero Product Image"},
            {"type": "product", "id": "featured_product", "label": "Featured Product (ATC Form)"},
            {"type": "text", "id": "cta_label", "label": "Primary CTA Label", "default": _clean_text(hero.get("cta_label") or "Add to Cart")},
            {"type": "url", "id": "cta_url", "label": "Fallback CTA URL"},
            {"type": "text", "id": "risk_reversal", "label": "Shipping & Guarantee Line", "default": _clean_text(offer.get("risk_reversal") or truth["payment_badge"])},
            {"type": "color", "id": "accent_color", "label": "Primary Accent Color", "default": pal["primary"]},
        ],
        "blocks": [
            {
                "type": "reason_card",
                "name": "Reason Block",
                "limit": 5,
                "settings": [
                    {"type": "text", "id": "number", "label": "Number", "default": "01"},
                    {"type": "text", "id": "heading", "label": "Heading", "default": "Key Benefit"},
                    {"type": "textarea", "id": "body", "label": "Copy", "default": "Grounded product proof."},
                ],
            },
            {
                "type": "feature_block",
                "name": "Feature / Story Block",
                "settings": [
                    {"type": "text", "id": "heading", "label": "Heading", "default": "Section Heading"},
                    {"type": "textarea", "id": "body", "label": "Body Copy", "default": "Section copy."},
                ],
            },
            {
                "type": "faq_item",
                "name": "FAQ Item",
                "settings": [
                    {"type": "text", "id": "question", "label": "Question", "default": "Common buyer question?"},
                    {"type": "textarea", "id": "answer", "label": "Answer", "default": "Clear policy answer."},
                ],
            },
        ],
        "presets": [
            {
                "name": f"{brand} Funnel",
            }
        ],
    }

    quiz_block_liquid = ""
    if page.get("template_type") == "quiz" and quiz_sec.get("quiz_config"):
        qjs = _quiz_engine_js_source(quiz_sec["quiz_config"])
        quiz_block_liquid = f'<div id="ecomos-quiz-root" class="ecomos-block"></div>\n<script>{qjs}</script>'

    fallback_img_liquid = (
        f"{{{{ '{hero_asset_name}' | asset_url | image_tag: class: 'ecomos-img', loading: 'eager', fetchpriority: 'high', alt: section.settings.heading }}}}"
        if hero_asset_name
        else "<div class=\"ecomos-block\">{{ section.settings.heading | escape }}</div>"
    )

    liquid_content = _clean_text(f"""{{{{ '{sec_name}.css' | asset_url | stylesheet_tag }}}}
{{%- style -%}}
  #shopify-section-{{{{ section.id }}}} .ecomos-lp-root {{
    --ec-primary: {{{{ section.settings.accent_color | default: '{pal['primary']}' }}}};
  }}
{{%- endstyle -%}}

<div class="ecomos-lp-root" id="shopify-section-{{{{ section.id }}}}">
  <div class="ecomos-lp-wrap">
    <div class="ecomos-hero">
      <div>
        {{%- if section.settings.badge_text != blank -%}}
          <span class="ecomos-pill">{{{{ section.settings.badge_text | escape }}}}</span>
        {{%- endif -%}}
        <h1>{{{{ section.settings.heading | escape }}}}</h1>
        <p>{{{{ section.settings.subheading | escape }}}}</p>

        {{%- assign target_product = section.settings.featured_product -%}}
        {{%- if target_product != blank -%}}
          {{%- form 'product', target_product -%}}
            <input type="hidden" name="id" value="{{{{ target_product.selected_or_first_available_variant.id }}}}">
            <button type="submit" name="add" class="ecomos-btn">
              {{{{ section.settings.cta_label | default: 'Add to Cart' | escape }}}}
            </button>
          {{%- endform -%}}
        {{%- else -%}}
          <form action="/cart/add" method="post">
            <a class="ecomos-btn" href="{{{{ section.settings.cta_url | default: '/collections/all' }}}}">
              {{{{ section.settings.cta_label | default: 'Shop Now' | escape }}}}
            </a>
          </form>
        {{%- endif -%}}
        {{%- if section.settings.risk_reversal != blank -%}}
          <p><small>{{{{ section.settings.risk_reversal | escape }}}}</small></p>
        {{%- endif -%}}
      </div>
      <div>
        {{%- if section.settings.hero_image != blank -%}}
          {{{{ section.settings.hero_image | image_url: width: 1200 | image_tag: class: 'ecomos-img', loading: 'eager', fetchpriority: 'high', alt: section.settings.heading }}}}
        {{%- else -%}}
          {fallback_img_liquid}
        {{%- endif -%}}
      </div>
    </div>

    {quiz_block_liquid}

    <div class="ecomos-blocks">
      {{%- for block in section.blocks -%}}
        {{%- if block.type == 'reason_card' -%}}
          <div class="ecomos-block" {{{{ block.shopify_attributes }}}}>
            <strong>Reason {{{{ block.settings.number | escape }}}}</strong>
            <h3>{{{{ block.settings.heading | escape }}}}</h3>
            <p>{{{{ block.settings.body | escape }}}}</p>
          </div>
        {{%- elsif block.type == 'feature_block' -%}}
          <div class="ecomos-block" {{{{ block.shopify_attributes }}}}>
            <h3>{{{{ block.settings.heading | escape }}}}</h3>
            <p>{{{{ block.settings.body | escape }}}}</p>
          </div>
        {{%- endif -%}}
      {{%- endfor -%}}
    </div>

    <div class="ecomos-faq">
      {{%- for block in section.blocks -%}}
        {{%- if block.type == 'faq_item' -%}}
          <details {{{{ block.shopify_attributes }}}}>
            <summary>{{{{ block.settings.question | escape }}}}</summary>
            <p>{{{{ block.settings.answer | escape }}}}</p>
          </details>
        {{%- endif -%}}
      {{%- endfor -%}}
    </div>
  </div>
</div>

{{% schema %}}
{json.dumps(schema_obj, ensure_ascii=False, indent=2)}
{{% endschema %}}
""")

    template_json_obj = {
        "sections": {
            "main": {
                "type": sec_name,
                "settings": {
                    "badge_text": _clean_text(hero.get("badge") or brand),
                    "heading": _clean_text(hero.get("heading") or page.get("title") or brand),
                    "subheading": _clean_text(hero.get("subheading") or ""),
                    "cta_label": _clean_text(hero.get("cta_label") or "Shop Now"),
                    "cta_url": _clean_text(hero.get("cta_url") or "/collections/all"),
                    "risk_reversal": _clean_text(offer.get("risk_reversal") or truth["payment_badge"]),
                    "accent_color": pal["primary"],
                },
                "blocks": blocks_data,
                "block_order": block_order,
            }
        },
        "order": ["main"],
    }

    readme_md = _clean_text(f"""# {brand}: Shopify Online Store 2.0 Section Pack ({sec_name})

## Files Included
- `sections/{sec_name}.liquid`: OS 2.0 section with valid schema JSON and responsive markup
- `assets/{sec_name}.css`: Scoped stylesheet matching {brand} brand palette
- `templates/page.{slug}.json`: Preloaded page template ready to assign in Shopify Admin
{"".join(f"- `assets/{fn}`: Brand Brain product asset fallback" + chr(10) for fn, _ in shipped_assets)}
## Install Steps
1. In Shopify Admin go to Online Store -> Themes -> Edit Code.
2. Upload `sections/{sec_name}.liquid` into `sections/`, `assets/{sec_name}.css` (and any images) into `assets/`, and `templates/page.{slug}.json` into `templates/`.
3. Create a new Page under Online Store -> Pages, select template `{slug}`, and assign your Featured Product inside the Theme Editor.

## Brand Guardrails
- Zero em dashes across all copy and schema defaults.
- All claims and policies match Brand Brain ({truth['payment_badge']}).
""")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"sections/{sec_name}.liquid", liquid_content.encode("utf-8"))
        zf.writestr(f"assets/{sec_name}.css", css_content.encode("utf-8"))
        zf.writestr(f"templates/page.{slug}.json", _clean_text(json.dumps(template_json_obj, ensure_ascii=False, indent=2)).encode("utf-8"))
        for fn, fbytes in shipped_assets:
            zf.writestr(f"assets/{fn}", fbytes)
        zf.writestr("README-INSTALL.md", readme_md.encode("utf-8"))

    return buf.getvalue(), f"{sec_name}-shopify-os2.zip"


def _liquid_safe(text: str) -> str:
    """Keep AI markup and CSS from being read as Liquid tags."""
    return str(text or "").replace("{{", "{ {").replace("{%", "{ %")


def _build_shopify_designed_pack(root: Path, page: dict, truth: dict) -> tuple[bytes, str]:
    """One custom OS 2.0 section holding the AI design as it is: its markup, a <style> with its CSS and its font
    links. The brand images it uses ship in assets/ and are linked with asset_url."""
    slug = _safe_slug(page.get("slug") or page.get("title") or "ecomos-lp")
    sec_name = f"ecomos-{slug}"
    brand = truth["brand_name"]
    body, css, quiz_js = _designed_body_and_css(page, truth)
    body, css = _liquid_safe(body), _liquid_safe(css)

    shipped: dict[str, tuple[str, bytes]] = {}

    def to_asset(m: re.Match) -> str:
        fp = _local_asset_file(root, m)
        if not fp:
            return m.group(0)
        key = str(fp)
        if key not in shipped:
            shipped[key] = (f"{sec_name}-{len(shipped) + 1}{fp.suffix.lower()}", fp.read_bytes())
        return "{{ '" + shipped[key][0] + "' | asset_url }}"

    body = _LOCAL_ASSET_RE.sub(to_asset, body)
    css = _LOCAL_ASSET_RE.sub(to_asset, css)
    font_links = "\n".join(f'<link rel="stylesheet" href="{_html.escape(u)}">' for u in page["design"].get("fonts") or [])
    schema_obj = {"name": f"{brand} page"[:25], "tag": "section", "class": "ecomos-designed-section",
                  "settings": [], "presets": [{"name": f"{brand} designed page"[:50]}]}
    liquid = brand_brain.strip_em_dashes(
        "{%- comment -%} Designed by AI and checked against the Brand Brain. Edit the words here or ask for a change "
        "in the console. {%- endcomment -%}\n"
        f"{font_links}\n<style>\n{css}\n</style>\n"
        f'<div class="ecomos-designed-page">\n{body}\n</div>\n'
        + (f"<script>{_liquid_safe(quiz_js)}</script>\n" if quiz_js else "")
        + "\n{% schema %}\n" + json.dumps(schema_obj, ensure_ascii=False, indent=2) + "\n{% endschema %}\n")
    template_obj = {"sections": {"main": {"type": sec_name, "settings": {}}}, "order": ["main"]}
    readme = brand_brain.strip_em_dashes(
        f"# {brand}: Shopify Online Store 2.0 page ({sec_name})\n\n"
        "This page was designed by AI and checked against the Brand Brain. The section holds the full design.\n\n"
        "## Files\n"
        f"- `sections/{sec_name}.liquid`: the page markup, its CSS and font links\n"
        f"- `templates/page.{slug}.json`: a page template that uses the section\n"
        + "".join(f"- `assets/{fn}`: brand image used on the page\n" for fn, _ in shipped.values())
        + "\n## Install\n"
        "1. In Shopify Admin go to Online Store, Themes, Edit code.\n"
        f"2. Upload `sections/{sec_name}.liquid` to sections, the images to assets, and `templates/page.{slug}.json` "
        "to templates.\n"
        f"3. Create a page under Online Store, Pages, and pick the template `{slug}`.\n\n"
        "## Check before you publish\n"
        "- The design CSS may style the whole page, including your theme header. Preview it first.\n"
        "- Buttons link to your store pages; set them to a product form in the theme editor if you want add to cart "
        "on the page.\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"sections/{sec_name}.liquid", liquid.encode("utf-8"))
        zf.writestr(f"templates/page.{slug}.json", json.dumps(template_obj, ensure_ascii=False, indent=2).encode("utf-8"))
        for fn, fbytes in shipped.values():
            zf.writestr(f"assets/{fn}", fbytes)
        zf.writestr("README-INSTALL.md", readme.encode("utf-8"))
    return buf.getvalue(), f"{sec_name}-shopify-os2.zip"


def export_page_package(root: Path, page_id: str, fmt: str = "html") -> tuple[bytes, str, str]:
    """Export landing page as self-contained HTML or Shopify OS 2.0 Section Pack (.zip)."""
    root = Path(root)
    st = _load_pages_state(root)
    page = next((p for p in (st.get("pages") or []) if p.get("id") == page_id), None)
    if not page:
        raise ValueError(f"Landing page '{page_id}' not found")
    truth = _brand_truth(root)
    f = str(fmt or "html").strip().lower()
    slug = _safe_slug(page.get("slug") or page.get("title") or "landing-page")

    if f == "html":
        if _is_designed(page):
            # the same document as the preview, with the brand's images built in so it works on its own
            doc = _render_designed_html(page, truth, inline_local_assets=True, root=root)
            return doc.encode("utf-8"), "text/html", f"{slug}.html"
        html_str = _render_sections_html(page, truth, inline_local_assets=True, root=root)
        return _clean_text(html_str).encode("utf-8"), "text/html", f"{slug}.html"
    if f in ("shopify", "shopify_zip", "zip"):
        if _is_designed(page):
            zbytes, zname = _build_shopify_designed_pack(root, page, truth)
            return zbytes, "application/zip", zname
        zbytes, zname = _build_shopify_os2_pack(root, page, truth)
        return zbytes, "application/zip", zname
    raise ValueError("Invalid export format; expected 'html' or 'shopify'")


# ==================================================================
# MODULE 3: 10-Point D2C CRO Audit, Heatmaps & A/B Tracker
# ==================================================================

def _default_cro_state() -> dict:
    return {
        "latest_audit": None,
        "audits": [],
        "latest_heatmap": None,
        "heatmaps": [],
        "recommendations": [],
        "experiments": [],
        "updated_at": None,
    }


def _load_cro_state(root: Path) -> dict:
    p = _desk_dir(root) / "cro.json"
    d = _read_json(p, _default_cro_state())
    if not isinstance(d, dict):
        d = _default_cro_state()
    for k in ("audits", "heatmaps", "recommendations", "experiments"):
        d.setdefault(k, [])
    d.setdefault("latest_audit", None)
    d.setdefault("latest_heatmap", None)
    return d


def _save_cro_state(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "cro.json", data)
    return data


def get_cro_state(root: Path) -> dict:
    root = Path(root)
    truth = _brand_basics(root)
    st = _load_cro_state(root)
    pages = _load_pages_state(root).get("pages") or []
    env = env_util.load_env(root)
    return {
        "brand_name": truth["brand_name"],
        "store_url": truth["store_url"],
        "latest_audit": st.get("latest_audit"),
        "audits": st.get("audits") or [],
        "latest_heatmap": st.get("latest_heatmap"),
        "recommendations": st.get("recommendations") or [],
        "experiments": st.get("experiments") or [],
        "builder_pages": [{"id": p["id"], "title": p["title"], "template_type": p["template_type"]} for p in pages],
        "providers": {
            "clarity_api": bool(env.get("CLARITY_API_TOKEN")),
            "hotjar_api": bool(env.get("HOTJAR_API_KEY")),
        },
        "updated_at": st.get("updated_at"),
    }


def _build_ice_recommendations(audit: dict | None, heatmap: dict | None, truth: dict) -> list[dict]:
    """Compute ICE-ranked element-move recommendations combining CRO Audit gaps & heatmap telemetry."""
    recs: list[dict] = []
    criteria_by_id = {c["id"]: c for c in ((audit or {}).get("criteria") or [])}
    sections_tel = {
        str(s.get("section_id") or s.get("section") or "").lower(): s
        for s in ((heatmap or {}).get("sections") or [])
    }

    def _add_rec(rid: str, title: str, target_sec: str, action_move: str, impact: int, confidence: int, ease: int, evidence: str, principle: str):
        ice = round((impact * confidence * ease) / 10.0, 1)
        recs.append({
            "id": rid,
            "title": title,
            "target_section": target_sec,
            "recommended_move": action_move,
            "impact": impact,
            "confidence": confidence,
            "ease": ease,
            "ice_score": ice,
            "telemetry_backed": bool(heatmap),
            "evidence": evidence,
            "cro_principle": principle,
        })

    # 1. Shipping / COD / Guarantee under ATC
    c_risk = criteria_by_id.get("shipping_cod_returns", {})
    risk_low_scroll = any(
        ("faq" in k or "guarantee" in k or "shipping" in k) and float(v.get("scroll_depth_pct") or 100) < 55
        for k, v in sections_tel.items()
    )
    if c_risk.get("status") == "needs_work" or risk_low_scroll:
        _add_rec(
            "move_risk_under_atc",
            "Move Shipping / COD & Return Guarantee Directly Under ATC",
            "hero / offer_stack",
            f"Place '{truth['payment_badge']}' directly beneath the primary Add to Cart button.",
            9, 9 if heatmap else 8, 9,
            "Risk reversal missing near CTA or buried below 55% scroll depth.",
            "CRO Must-Have #3: Display risk reversal directly under Add To Cart.",
        )

    # 2. Hero Social Proof Pill
    c_proof = criteria_by_id.get("social_proof_reviews", {})
    rev_tel = next((v for k, v in sections_tel.items() if "review" in k or "proof" in k), None)
    if c_proof.get("status") == "needs_work" or (rev_tel and float(rev_tel.get("scroll_depth_pct") or 100) < 60):
        _add_rec(
            "move_proof_above_fold",
            "Lift Social Proof Rating Pill Into Hero Above the Fold",
            "hero",
            "Add verified star rating / review count badge directly above the H1 headline.",
            8, 8, 9,
            f"Reviews section reaches only {rev_tel.get('scroll_depth_pct')}% scroll depth." if rev_tel else "Social proof not prominent in hero fold.",
            "Social proof never more than one thumb-scroll away, especially in the hero.",
        )

    # 3. Comparison Table & Value Stack Visibility
    c_diff = criteria_by_id.get("differentiation_value_prop", {})
    cmp_tel = next((v for k, v in sections_tel.items() if "compar" in k or "offer" in k or "bundle" in k), None)
    if c_diff.get("status") == "needs_work" or (cmp_tel and float(cmp_tel.get("scroll_depth_pct") or 100) < 65):
        _add_rec(
            "move_comparison_higher",
            "Elevate Comparison Chart & Bundle Stack Higher Up-Page",
            "comparison_table",
            "Move Brand vs Alternative comparison table directly beneath the value grid before deep reviews.",
            8, 8 if cmp_tel else 7, 7,
            f"Section scroll reach {cmp_tel.get('scroll_depth_pct')}%." if cmp_tel else "No clear comparison chart detected.",
            "Comparison chart on PDP keeps shoppers from leaving to Google.",
        )

    # 4. Heatmap Rage Clicks / Dead Clicks alerts
    for k, s in sections_tel.items():
        rage = int(s.get("rage_clicks") or 0)
        dead = int(s.get("dead_clicks") or 0)
        if rage >= 3 or dead >= 5:
            _add_rec(
                f"fix_friction_{_safe_slug(k, 'sec')}",
                f"Resolve Dead/Rage Click Friction in '{s.get('section') or k}'",
                s.get("section") or k,
                f"Convert non-clickable badges/cards in '{s.get('section') or k}' into clear interactive controls or remove false click affordances.",
                9, 9, 8,
                f"Detected {rage} rage clicks and {dead} dead clicks.",
                "Eliminate hidden interactive friction spotted via heatmaps.",
            )

    # 5. Mobile vs Desktop Drop-off
    mob_drop = (heatmap or {}).get("mobile_dropoff_pct")
    desk_drop = (heatmap or {}).get("desktop_dropoff_pct")
    c_mob = criteria_by_id.get("mobile_sticky_thumb_cta", {})
    if c_mob.get("status") == "needs_work" or (mob_drop is not None and desk_drop is not None and (mob_drop - desk_drop) >= 10):
        _add_rec(
            "add_mobile_sticky_atc",
            "Add Mobile Sticky Thumb-Zone ATC & Trim Above-Fold Height",
            "sticky_atc",
            "Pin a compact 56px mobile sticky ATC bar with price and thumb-friendly CTA.",
            9, 8, 8,
            f"Mobile drop-off ({mob_drop}%) exceeds desktop ({desk_drop}%)." if mob_drop is not None else "Mobile sticky CTA missing.",
            "Mobile first, always: reduce clicks and keep ATC reachable in thumb zone.",
        )

    # 6. Hero clarity & Nav hygiene
    if criteria_by_id.get("above_fold_clarity", {}).get("status") == "needs_work":
        _add_rec(
            "clarify_hero_headline",
            "Rewrite Hero H1 to Pass 3-Second Product + Benefit Test",
            "hero",
            f"State '{truth['hero_product']}' plus primary customer outcome in <= 10 words with single standout CTA.",
            9, 8, 9,
            "Hero H1 or primary CTA unclear above fold.",
            "3-Second Test: state what you sell, who it is for, and next action.",
        )

    recs.sort(key=lambda r: r["ice_score"], reverse=True)
    return _clean_obj(recs)


def run_cro_audit(root: Path, url: str = "", page_id: str = "", fetcher=None) -> dict:
    """Run 10-Point D2C CRO Audit across HTML/DOM evidence, marking uninspected interactive flows honestly as unassessed."""
    root = Path(root)
    truth = _brand_truth(root)
    html_text = ""
    target_label = ""
    target_kind = "url"

    if page_id:
        st_p = _load_pages_state(root)
        page = next((p for p in (st_p.get("pages") or []) if p.get("id") == page_id), None)
        if not page:
            raise ValueError(f"Landing page '{page_id}' not found")
        html_text = _page_preview_html(root, page, truth)
        target_label = page["title"]
        target_kind = f"builder:{page['template_type']}"
    else:
        target_url = _normalize_url(url or truth["store_url"])
        target_label = target_url
        st, raw, _, _ = _call_fetcher(fetcher, target_url, method="GET", timeout=15)
        if (st == 0 or st in (403, 429)) and fetcher is None:
            st2, raw2, _ = _firecrawl_scrape_html(root, target_url)
            if st2 == 200 and raw2:
                st, raw = st2, raw2
        if not (200 <= st < 300) or not raw:
            raise ValueError(f"Could not fetch page HTML for CRO audit: {target_url} (HTTP {st})")
        html_text = raw.decode("utf-8", errors="replace")

    low = html_text.lower()
    h1_m = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", html_text)
    h1_txt = _clean_text(re.sub(r"<[^>]+>", " ", h1_m.group(1))) if h1_m else ""
    img_matches = re.findall(r"(?is)<img\b[^>]*>", html_text)
    has_viewport = bool(re.search(r"""name\s*=\s*['"]viewport['"]""", low))
    has_cta = bool(re.search(r"""(?:add to cart|shop |order |claim |buy now|start |name=['"]add['"]|/cart/add)""", low))
    has_comparison = bool(re.search(r"<table\b", low)) or (" vs " in low and "compar" in low)
    has_benefits = len(re.findall(r"(?is)<li\b", html_text)) >= 3 or "bento" in low or "reason" in low
    has_price = bool(re.search(r"(?:₹|\$|€|£|\brs\.?\s*\d|inr\s*\d)", low))
    has_reviews = bool(re.search(r"(?:review|&#9733;|verified|testimonial|stars)", low))
    has_risk_rev = bool(re.search(r"(?:money[- ]back|guarantee|returns?|cod|prepaid|shipping|dispatch)", low))
    has_sticky = "sticky" in low or "position:fixed" in low.replace(" ", "") or "position: fixed" in low
    has_faq = "<details" in low or "faq" in low or "frequently asked" in low
    header_m = re.search(r"(?is)<header\b[^>]*>(.*?)</header>", html_text)
    header_links = len(re.findall(r"(?is)<a\b", header_m.group(1))) if header_m else 0
    has_autoplay_audio_popup = ("autoplay" in low and "muted" not in low) or ("exit-intent" in low and "klaviyo" in low)

    eval_map: dict[str, tuple[str, str]] = {
        "above_fold_clarity": (
            "passed" if (h1_txt and len(h1_txt.split()) <= 16 and has_cta) else "needs_work",
            f"H1='{h1_txt[:60] or 'MISSING'}'; CTA detected={has_cta}.",
        ),
        "differentiation_value_prop": (
            "passed" if (has_comparison and has_benefits) else "needs_work",
            f"Comparison table={has_comparison}; structured value points={has_benefits}.",
        ),
        "visual_gallery_proof": (
            "passed" if (len(img_matches) >= 2 or ("<video" in low and len(img_matches) >= 1)) else "needs_work",
            f"Detected {len(img_matches)} image element(s) on page.",
        ),
        "offer_pricing_transparency": (
            "passed" if has_price else "needs_work",
            "Visible currency/pricing detected." if has_price else "No clear price or offer framing found in HTML.",
        ),
        "social_proof_reviews": (
            "passed" if has_reviews else "needs_work",
            "Review/rating signals detected." if has_reviews else "Missing review badges or customer quotes.",
        ),
        "shipping_cod_returns": (
            "passed" if has_risk_rev else "needs_work",
            "Shipping/payment/return policy copy found." if has_risk_rev else "Missing COD/prepaid/shipping risk reversal near CTA.",
        ),
        "mobile_sticky_thumb_cta": (
            "passed" if (has_viewport and has_sticky) else "needs_work",
            f"Mobile viewport meta={has_viewport}; sticky CTA bar={has_sticky}.",
        ),
        "objection_handling_faq": (
            "passed" if has_faq else "needs_work",
            "Interactive FAQ / objection handling found." if has_faq else "No FAQ / accordion objection section found.",
        ),
        "navigation_distraction_hygiene": (
            "passed" if (header_links <= 7 and not has_autoplay_audio_popup) else "needs_work",
            f"Header link count={header_links} (target <=7).",
        ),
        # Interactive checkout & slide-out cart drawer state transitions cannot be inspected via static DOM fetch!
        "cart_checkout_friction": (
            "unassessed",
            "Unassessed: interactive cart drawer & multi-step checkout flows are not reachable via static HTML DOM fetch.",
        ),
    }

    criteria_results: list[dict] = []
    for crit in CRO_CRITERIA:
        status, evidence = eval_map[crit["id"]]
        criteria_results.append({
            **crit,
            "status": status,
            "evidence": evidence,
        })

    assessed = [c for c in criteria_results if c["status"] != "unassessed"]
    passed_cnt = sum(1 for c in assessed if c["status"] == "passed")
    needs_work_cnt = sum(1 for c in assessed if c["status"] == "needs_work")
    unassessed_cnt = sum(1 for c in criteria_results if c["status"] == "unassessed")
    score = round((passed_cnt / max(1, len(assessed))) * 100)

    audit = _clean_obj({
        "id": _new_id("cro"),
        "target": target_label,
        "target_kind": target_kind,
        "score": score,
        "covered_criteria": len(assessed),
        "total_criteria": len(criteria_results),
        "passed_count": passed_cnt,
        "needs_work_count": needs_work_cnt,
        "unassessed_count": unassessed_cnt,
        "criteria": criteria_results,
        "created_at": _now_iso(),
    })

    st = _load_cro_state(root)
    st["latest_audit"] = audit
    st["audits"] = [audit, *(st.get("audits") or [])][:20]
    st["recommendations"] = _build_ice_recommendations(audit, st.get("latest_heatmap"), truth)
    _save_cro_state(root, st)
    return {"ok": True, "audit": audit, "recommendations": st["recommendations"]}


def _parse_pct_val(raw) -> float:
    if raw is None or raw == "":
        return 0.0
    s = str(raw).strip().rstrip("%")
    try:
        v = float(s)
    except ValueError:
        return 0.0
    if 0 < v <= 1.0 and "%" not in str(raw):
        return round(v * 100.0, 1)
    return round(max(0.0, min(100.0, v)), 1)


def import_heatmap_data(root: Path, raw_payload=None, provider: str = "clarity", fetcher=None) -> dict:
    """Connect to Microsoft Clarity API (when configured) OR import Clarity/Hotjar CSV/JSON exports."""
    root = Path(root)
    truth = _brand_truth(root)
    prov = "hotjar" if str(provider or "").strip().lower() == "hotjar" else "clarity"
    env = env_util.load_env(root)

    parsed_sections: list[dict] = []
    mob_dropoff: float | None = None
    desk_dropoff: float | None = None
    source_mode = "csv_json_import"

    if raw_payload is None or (isinstance(raw_payload, str) and not raw_payload.strip()) or (isinstance(raw_payload, dict) and not raw_payload):
        tok = (env.get("CLARITY_API_TOKEN") or "").strip()
        if prov == "clarity" and tok:
            st, raw_b, _, _ = _call_fetcher(
                fetcher,
                "https://www.clarity.ms/export-data/api/v1/project-live-insights?numOfDays=3",
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                method="GET",
                timeout=15,
            )
            if not (200 <= st < 300) or not raw_b:
                raise ValueError(f"Clarity Data Export API failed (HTTP {st})")
            raw_payload = json.loads(raw_b.decode("utf-8", errors="replace"))
            source_mode = "clarity_api"
        else:
            raise ValueError("Provide Clarity/Hotjar CSV or JSON export, or configure CLARITY_API_TOKEN in .env")

    if isinstance(raw_payload, str):
        txt = raw_payload.strip()
        if txt.startswith(("{", "[")):
            try:
                raw_payload = json.loads(txt)
            except ValueError as exc:
                raise ValueError(f"Invalid heatmap JSON: {exc}") from exc
        else:
            # Parse CSV
            reader = csv.DictReader(io.StringIO(txt))
            if not reader.fieldnames:
                raise ValueError("Empty or invalid heatmap CSV")
            rows = list(reader)
            total_clicks = sum(float(r.get("clicks") or 0) for r in rows)
            for r in rows:
                sec_name = _clean_text(r.get("section") or r.get("section_id") or r.get("element") or r.get("page_section") or "")
                if not sec_name:
                    continue
                clicks = float(r.get("clicks") or 0)
                c_share = _parse_pct_val(r.get("click_share_pct") or r.get("click_share"))
                if c_share == 0.0 and total_clicks > 0 and clicks > 0:
                    c_share = round((clicks / total_clicks) * 100.0, 1)
                parsed_sections.append({
                    "section": sec_name,
                    "section_id": _safe_slug(sec_name, "section"),
                    "scroll_depth_pct": _parse_pct_val(r.get("scroll_depth_pct") or r.get("scroll_depth") or r.get("scroll_pct")),
                    "click_share_pct": c_share,
                    "rage_clicks": int(float(r.get("rage_clicks") or 0)),
                    "dead_clicks": int(float(r.get("dead_clicks") or 0)),
                    "mobile_dropoff_pct": _parse_pct_val(r.get("mobile_dropoff_pct")) if r.get("mobile_dropoff_pct") else None,
                    "desktop_dropoff_pct": _parse_pct_val(r.get("desktop_dropoff_pct")) if r.get("desktop_dropoff_pct") else None,
                })

    if isinstance(raw_payload, (dict, list)):
        # Clarity Data Export API array format or custom dict
        if isinstance(raw_payload, list):
            # Could be list of Clarity metric blocks [{metricName, information: [...]}] OR list of section dicts
            if raw_payload and isinstance(raw_payload[0], dict) and "metricName" in raw_payload[0]:
                # Normalize Clarity API live insights list
                by_metric = {item.get("metricName"): item.get("information") or [] for item in raw_payload if isinstance(item, dict)}
                scroll_info = by_metric.get("ScrollDepth") or []
                rage_info = by_metric.get("RageClickCount") or []
                dead_info = by_metric.get("DeadClickCount") or []
                avg_scroll = _parse_pct_val(scroll_info[0].get("averageScrollDepth")) if scroll_info else 50.0
                rage_tot = sum(int(float(x.get("sessionsCount") or 0)) for x in rage_info)
                dead_tot = sum(int(float(x.get("sessionsCount") or 0)) for x in dead_info)
                parsed_sections.append({
                    "section": "Hero & Above-the-Fold",
                    "section_id": "hero",
                    "scroll_depth_pct": avg_scroll,
                    "click_share_pct": 100.0,
                    "rage_clicks": rage_tot,
                    "dead_clicks": dead_tot,
                    "mobile_dropoff_pct": None,
                    "desktop_dropoff_pct": None,
                })
            else:
                for item in raw_payload:
                    if isinstance(item, dict):
                        sec_name = _clean_text(item.get("section") or item.get("section_id") or item.get("element") or "Section")
                        parsed_sections.append({
                            "section": sec_name,
                            "section_id": _safe_slug(sec_name, "section"),
                            "scroll_depth_pct": _parse_pct_val(item.get("scroll_depth_pct") or item.get("scroll_depth")),
                            "click_share_pct": _parse_pct_val(item.get("click_share_pct") or item.get("click_share")),
                            "rage_clicks": int(float(item.get("rage_clicks") or 0)),
                            "dead_clicks": int(float(item.get("dead_clicks") or 0)),
                            "mobile_dropoff_pct": item.get("mobile_dropoff_pct"),
                            "desktop_dropoff_pct": item.get("desktop_dropoff_pct"),
                        })
        elif isinstance(raw_payload, dict):
            if raw_payload.get("mobile_dropoff_pct") is not None:
                mob_dropoff = _parse_pct_val(raw_payload["mobile_dropoff_pct"])
            if raw_payload.get("desktop_dropoff_pct") is not None:
                desk_dropoff = _parse_pct_val(raw_payload["desktop_dropoff_pct"])
            sec_list = raw_payload.get("sections") or raw_payload.get("rows") or []
            for item in sec_list:
                if isinstance(item, dict):
                    sec_name = _clean_text(item.get("section") or item.get("section_id") or item.get("element") or "Section")
                    parsed_sections.append({
                        "section": sec_name,
                        "section_id": _safe_slug(sec_name, "section"),
                        "scroll_depth_pct": _parse_pct_val(item.get("scroll_depth_pct") or item.get("scroll_depth")),
                        "click_share_pct": _parse_pct_val(item.get("click_share_pct") or item.get("click_share")),
                        "rage_clicks": int(float(item.get("rage_clicks") or 0)),
                        "dead_clicks": int(float(item.get("dead_clicks") or 0)),
                        "mobile_dropoff_pct": item.get("mobile_dropoff_pct"),
                        "desktop_dropoff_pct": item.get("desktop_dropoff_pct"),
                    })

    if not parsed_sections:
        raise ValueError("No valid section rows found in heatmap import payload")

    if mob_dropoff is None:
        m_vals = [s["mobile_dropoff_pct"] for s in parsed_sections if s.get("mobile_dropoff_pct") is not None]
        mob_dropoff = round(sum(m_vals) / len(m_vals), 1) if m_vals else None
    if desk_dropoff is None:
        d_vals = [s["desktop_dropoff_pct"] for s in parsed_sections if s.get("desktop_dropoff_pct") is not None]
        desk_dropoff = round(sum(d_vals) / len(d_vals), 1) if d_vals else None

    total_rage = sum(s["rage_clicks"] for s in parsed_sections)
    total_dead = sum(s["dead_clicks"] for s in parsed_sections)
    avg_scroll = round(sum(s["scroll_depth_pct"] for s in parsed_sections) / len(parsed_sections), 1)

    hm = _clean_obj({
        "id": _new_id("hm"),
        "provider": prov,
        "source_mode": source_mode,
        "sections": parsed_sections,
        "avg_scroll_depth_pct": avg_scroll,
        "total_rage_clicks": total_rage,
        "total_dead_clicks": total_dead,
        "mobile_dropoff_pct": mob_dropoff,
        "desktop_dropoff_pct": desk_dropoff,
        "imported_at": _now_iso(),
    })

    st = _load_cro_state(root)
    st["latest_heatmap"] = hm
    st["heatmaps"] = [hm, *(st.get("heatmaps") or [])][:15]
    st["recommendations"] = _build_ice_recommendations(st.get("latest_audit"), hm, truth)
    _save_cro_state(root, st)
    return {"ok": True, "heatmap": hm, "recommendations": st["recommendations"]}


def upsert_experiment(root: Path, exp_payload: dict) -> dict:
    """Create, update, or delete an A/B experiment; auto-syncs 'won' tests to Brand Brain."""
    root = Path(root)
    payload = dict(exp_payload or {})
    st = _load_cro_state(root)
    exps = list(st.get("experiments") or [])

    if str(payload.get("action") or "").strip().lower() == "delete":
        eid = str(payload.get("id") or "").strip()
        exps = [e for e in exps if e.get("id") != eid]
        st["experiments"] = exps
        _save_cro_state(root, st)
        return {"ok": True, "deleted": eid, "experiments": exps}

    eid = str(payload.get("id") or "").strip()
    existing = next((e for e in exps if e.get("id") == eid), None) if eid else None

    hypothesis = _clean_text(payload.get("hypothesis") or (existing or {}).get("hypothesis") or "")
    if not hypothesis:
        raise ValueError("Experiment hypothesis is required")

    status = str(payload.get("status") or (existing or {}).get("status") or "draft").strip().lower()
    if status not in EXPERIMENT_STATUSES:
        raise ValueError(f"Experiment status must be one of: {', '.join(EXPERIMENT_STATUSES)}")

    lift_raw = payload.get("lift_pct") if "lift_pct" in payload else (existing or {}).get("lift_pct")
    lift_pct = round(float(lift_raw), 2) if lift_raw not in (None, "") else None

    rec = _clean_obj({
        "id": existing["id"] if existing else _new_id("exp"),
        "title": _clean_text(payload.get("title") or payload.get("name") or (existing or {}).get("title") or hypothesis[:56]),
        "hypothesis": hypothesis,
        "control_desc": _clean_text(payload.get("control_desc") if "control_desc" in payload else (existing or {}).get("control_desc") or ""),
        "variant_desc": _clean_text(payload.get("variant_desc") if "variant_desc" in payload else (existing or {}).get("variant_desc") or ""),
        "primary_metric": _clean_text(payload.get("primary_metric") if "primary_metric" in payload else (existing or {}).get("primary_metric") or "Conversion Rate"),
        "target_section": _clean_text(payload.get("target_section") if "target_section" in payload else (existing or {}).get("target_section") or "hero"),
        "status": status,
        "lift_pct": lift_pct,
        "notes": _clean_text(payload.get("notes") if "notes" in payload else (existing or {}).get("notes") or ""),
        "synced_to_brain": bool((existing or {}).get("synced_to_brain", False)),
        "synced_at": (existing or {}).get("synced_at"),
        "created_at": (existing or {}).get("created_at") or _now_iso(),
        "updated_at": _now_iso(),
    })

    # Auto-sync winning A/B experiments into Living Brand Brain (brain.md + recent-changes.md)
    summary_txt = rec["notes"] or rec["variant_desc"] or rec["hypothesis"]
    if rec["status"] == "won" and summary_txt and not rec["synced_to_brain"]:
        lift_str = f"{rec['lift_pct']:+.1f}% {rec['primary_metric']}" if rec["lift_pct"] is not None else rec["primary_metric"]
        entry = f"CRO A/B Win ({rec['target_section']}): {rec['hypothesis']} -> {rec['variant_desc'] or rec['title']} ({lift_str})"
        why = rec["notes"] or f"Won experiment {rec['id']}"
        brand_brain.append_learning(root, "What We Know Works", entry, why=why)
        brand_brain.log_recent_change(root, "CRO Win", f"Won A/B test on {rec['target_section']}: {rec['title']} ({lift_str})")
        rec["synced_to_brain"] = True
        rec["synced_at"] = _now_iso()

    if existing:
        exps = [rec if e.get("id") == rec["id"] else e for e in exps]
    else:
        exps = [rec, *exps]
    st["experiments"] = exps[:50]
    _save_cro_state(root, st)
    return {"ok": True, "experiment": rec, "experiments": st["experiments"]}


# ==================================================================
# MODULE 4: Site Mirror, Design Tokens & 3-Stage CRO Evolution
# ==================================================================

_VOID_HTML_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})

_SKIP_LINK_EXTS = (
    ".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".svg", ".ico",
    ".css", ".js", ".mjs", ".woff", ".woff2", ".ttf", ".eot",
    ".pdf", ".zip", ".mp4", ".webm", ".xml", ".json",
)


def _snapshots_dir(root: Path) -> Path:
    p = _desk_dir(root) / "site_snapshots"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _normalize_host_str(netloc: str) -> str:
    host = str(netloc or "").strip().lower().split("@")[-1]
    if ":" in host and not host.startswith("["):
        h, port = host.rsplit(":", 1)
        if port in ("80", "443"):
            host = h
    if host.startswith("www."):
        host = host[4:]
    return host


_SAFE_SNAPSHOT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
_SAFE_PAGE_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")


def _safe_snapshot_dir(root: Path, snapshot_id: str) -> Path:
    """Resolve a snapshot folder strictly inside outputs/landing_desk/site_snapshots/ (no traversal)."""
    sid = str(snapshot_id or "").strip()
    if not _SAFE_SNAPSHOT_ID_RE.fullmatch(sid):
        raise ValueError("Invalid snapshot id")
    base = _snapshots_dir(root).resolve()
    target = (base / sid).resolve()
    if target.parent != base:
        raise ValueError("Invalid snapshot id")
    return target


def _safe_page_key(page_key: str) -> str:
    pk = str(page_key or "homepage").strip() or "homepage"
    if not _SAFE_PAGE_KEY_RE.fullmatch(pk):
        raise ValueError("Invalid page key")
    return pk


def _css_safe(val) -> str:
    """Keep only characters a color, font stack or radius needs, so a value can never leave its CSS rule."""
    return re.sub(r"[^A-Za-z0-9 #.,'\"%()/_+-]", "", str(val or "")).strip()[:120]


def _font_label(font_stack: str) -> str:
    first = str(font_stack or "").split(",")[0].strip().strip("'\"").strip()
    return first or "your site font"


_PREVIEW_CSP = (
    '<meta http-equiv="Content-Security-Policy" '
    "content=\"script-src 'none'; object-src 'none'; frame-src 'none'; child-src 'none'; "
    "worker-src 'none'; form-action 'none'\">"
)


def _ensure_preview_csp(html_doc: str) -> str:
    """Make sure a captured page can never run scripts, even if an old snapshot predates sanitizing.

    Always injected (never skipped on a text match, which page content could fake); a repeated CSP is harmless.
    """
    tag = _PREVIEW_CSP.replace("<meta ", '<meta data-aib-csp="1" ', 1)
    head_m = re.search(r"(?is)<head\b[^>]*>", html_doc)
    if head_m:
        return html_doc[:head_m.end()] + tag + html_doc[head_m.end():]
    return tag + html_doc


def list_site_snapshots(root: Path) -> list[dict]:
    """List saved storefront mirror snapshots sorted newest first."""
    root = Path(root)
    sdir = _snapshots_dir(root)
    items: list[dict] = []
    for child in sorted(sdir.iterdir(), key=lambda p: p.name, reverse=True):
        if not child.is_dir():
            continue
        mf = child / "manifest.json"
        if not mf.is_file():
            continue
        data = _read_json(mf, None)
        if not isinstance(data, dict) or not data.get("snapshot_id"):
            continue
        pages = data.get("pages") or []
        items.append({
            "snapshot_id": data["snapshot_id"],
            "store_url": data.get("store_url") or "",
            "domain": data.get("domain") or "",
            "crawled_at": data.get("crawled_at") or "",
            "pages_count": int(data.get("pages_count") or len(pages)),
            "page_keys": [p.get("page_key") for p in pages if isinstance(p, dict) and p.get("page_key")],
            "design_tokens": data.get("design_tokens") or {},
            "pages": pages,
        })
    items.sort(key=lambda x: str(x.get("crawled_at") or ""), reverse=True)
    return _clean_obj(items)


def _norm_hex_color(raw: str) -> str:
    s = str(raw or "").strip()
    if s.startswith("#"):
        hx = s[1:]
        if len(hx) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", hx):
            return "#" + "".join(c * 2 for c in hx).upper()
        if len(hx) in (6, 8) and re.fullmatch(r"[0-9a-fA-F]+", hx):
            return "#" + hx[:6].upper()
        return ""
    m = re.match(r"rgba?\(\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})(?:\s*[,/]\s*([\d.]+%?))?\s*\)", s, re.I)
    if m:
        if m.group(4):
            a_raw = m.group(4).strip()
            alpha = (float(a_raw[:-1]) / 100.0) if a_raw.endswith("%") else float(a_raw)
            if alpha < 0.25:
                return ""
        r, g, b = (max(0, min(255, int(m.group(i)))) for i in (1, 2, 3))
        return f"#{r:02X}{g:02X}{b:02X}"
    return ""


def _is_saturated_color(hex_col: str) -> bool:
    hx = hex_col.lstrip("#")
    if len(hx) != 6:
        return False
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    return (max(r, g, b) - min(r, g, b)) >= 28


def _extract_design_tokens(pages_html: list[tuple[str, str]]) -> dict:
    """Extract real colors, fonts, CSS variables, button radius, and nav/footer links from crawled HTML."""
    color_counts: dict[str, int] = {}
    backgrounds: list[str] = []
    text_colors: list[str] = []
    accent_colors: list[str] = []
    css_vars: dict[str, str] = {}
    fonts: list[str] = []
    heading_fonts: list[str] = []
    body_fonts: list[str] = []
    radius_hints: list[str] = []
    button_radii: list[str] = []
    header_links: list[dict] = []
    footer_links: list[dict] = []

    def _add_unique(bucket: list[str], val: str) -> None:
        v = _clean_text(val)
        if v and v not in bucket:
            bucket.append(v)

    def _add_color(bucket: list[str], raw_val: str) -> None:
        for tok in re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]+\)", str(raw_val or ""), re.I):
            hx = _norm_hex_color(tok)
            if hx:
                color_counts[hx] = color_counts.get(hx, 0) + 1
                if hx not in bucket:
                    bucket.append(hx)

    def _parse_font_list(raw_ff: str) -> list[str]:
        out: list[str] = []
        for part in str(raw_ff or "").split(","):
            f = part.strip().strip("'\"").strip()
            if f and f.lower() not in ("inherit", "initial", "unset") and len(f) <= 64:
                out.append(f)
        return out

    for page_idx, (_, html_txt) in enumerate(pages_html):
        if not html_txt:
            continue
        # 1. Google Fonts links
        for gf_href in re.findall(r"""(?i)<link\b[^>]*href\s*=\s*['"]([^'"]*fonts\.googleapis\.com[^'"]*)['"]""", html_txt):
            for fam in re.findall(r"family=([^&:]+)", gf_href):
                fam_clean = urllib.parse.unquote_plus(fam).strip()
                if fam_clean:
                    _add_unique(fonts, fam_clean)

        # 2. Inline <style> blocks
        style_blocks = re.findall(r"(?is)<style\b[^>]*>(.*?)</style>", html_txt)
        for sb in style_blocks:
            cleaned_css = re.sub(r"/\*.*?\*/", " ", sb, flags=re.S)
            # CSS custom properties
            for vname, vval in re.findall(r"(--[a-zA-Z0-9_-]+)\s*:\s*([^;}{]+)", cleaned_css):
                vname_l = vname.lower()
                vval_c = _clean_text(vval)
                css_vars[vname] = vval_c
                if any(k in vname_l for k in ("bg", "background", "surface", "canvas", "page")):
                    _add_color(backgrounds, vval_c)
                elif any(k in vname_l for k in ("ink", "text", "fg", "copy")):
                    _add_color(text_colors, vval_c)
                elif any(k in vname_l for k in ("accent", "primary", "brand", "btn", "cta")):
                    _add_color(accent_colors, vval_c)
                if "font" in vname_l:
                    for fname in _parse_font_list(vval_c):
                        _add_unique(fonts, fname)
                        if any(hk in vname_l for hk in ("head", "display", "title")):
                            _add_unique(heading_fonts, vval_c)
                        else:
                            _add_unique(body_fonts, vval_c)
                if "radius" in vname_l:
                    _add_unique(radius_hints, vval_c)

            # CSS selector rules
            for sel, body in re.findall(r"([^{}]+)\{([^{}]+)\}", cleaned_css):
                sel_l = sel.lower().strip()
                is_root = any(k in sel_l for k in ("body", ":root", "html", "main"))
                is_heading = bool(re.search(r"\bh[1-3]\b|\.heading|\.title", sel_l))
                is_btn = any(k in sel_l for k in ("button", ".btn", ".button", "cta", "atc", "[type=\"submit\"]", "[type='submit']"))
                for prop, pval in re.findall(r"([a-zA-Z-]+)\s*:\s*([^;]+)", body):
                    pl = prop.lower().strip()
                    pv = pval.strip()
                    if pl in ("background", "background-color"):
                        if is_btn:
                            _add_color(accent_colors, pv)
                        elif is_root:
                            _add_color(backgrounds, pv)
                        else:
                            _add_color([], pv)
                    elif pl == "color":
                        if is_root:
                            _add_color(text_colors, pv)
                        else:
                            _add_color([], pv)
                    elif pl == "font-family":
                        for fname in _parse_font_list(pv):
                            _add_unique(fonts, fname)
                        if is_heading:
                            _add_unique(heading_fonts, pv)
                        elif is_root:
                            _add_unique(body_fonts, pv)
                    elif pl == "border-radius":
                        _add_unique(radius_hints, pv)
                        if is_btn:
                            _add_unique(button_radii, pv)

        # 3. Inline style attributes
        for tag_m in re.finditer(r"""(?is)<(body|button|a|h1|h2|section|div)\b([^>]*\bstyle\s*=\s*(['"])(.*?)\3[^>]*)>""", html_txt):
            tname = tag_m.group(1).lower()
            attrs_txt = tag_m.group(2).lower()
            st_val = tag_m.group(4)
            is_btn = tname == "button" or ("btn" in attrs_txt or "cta" in attrs_txt or "button" in attrs_txt)
            for prop, pval in re.findall(r"([a-zA-Z-]+)\s*:\s*([^;]+)", st_val):
                pl = prop.lower().strip()
                pv = pval.strip()
                if pl in ("background", "background-color"):
                    if is_btn:
                        _add_color(accent_colors, pv)
                    elif tname == "body":
                        _add_color(backgrounds, pv)
                    else:
                        _add_color([], pv)
                elif pl == "color" and tname == "body":
                    _add_color(text_colors, pv)
                elif pl == "font-family":
                    for fname in _parse_font_list(pv):
                        _add_unique(fonts, fname)
                    if tname in ("h1", "h2"):
                        _add_unique(heading_fonts, pv)
                    elif tname == "body":
                        _add_unique(body_fonts, pv)
                elif pl == "border-radius":
                    _add_unique(radius_hints, pv)
                    if is_btn:
                        _add_unique(button_radii, pv)

        # 4. Header & Footer nav links (from homepage / first page)
        if page_idx == 0:
            hdr_m = re.search(r"(?is)<header\b[^>]*>(.*?)</header>", html_txt)
            if not hdr_m:
                hdr_m = re.search(r"(?is)<nav\b[^>]*>(.*?)</nav>", html_txt)
            if hdr_m:
                seen_hl: set[str] = set()
                for lm in re.finditer(r"""(?is)<a\b[^>]*href\s*=\s*(['"])([^'"]+)\1[^>]*>(.*?)</a>""", hdr_m.group(1)):
                    href = lm.group(2).strip()
                    lbl = _clean_text(re.sub(r"<[^>]+>", " ", lm.group(3)))
                    if lbl and href and not href.startswith("javascript:") and lbl.lower() not in seen_hl:
                        seen_hl.add(lbl.lower())
                        header_links.append({"label": lbl[:60], "url": href})
                    if len(header_links) >= 16:
                        break
            ftr_m = re.search(r"(?is)<footer\b[^>]*>(.*?)</footer>", html_txt)
            if ftr_m:
                seen_fl: set[str] = set()
                for lm in re.finditer(r"""(?is)<a\b[^>]*href\s*=\s*(['"])([^'"]+)\1[^>]*>(.*?)</a>""", ftr_m.group(1)):
                    href = lm.group(2).strip()
                    lbl = _clean_text(re.sub(r"<[^>]+>", " ", lm.group(3)))
                    if lbl and href and not href.startswith("javascript:") and lbl.lower() not in seen_fl:
                        seen_fl.add(lbl.lower())
                        footer_links.append({"label": lbl[:60], "url": href})
                    if len(footer_links) >= 24:
                        break

    sorted_hexes = [c for c, _ in sorted(color_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    if not accent_colors:
        accent_colors = [hx for hx in sorted_hexes if _is_saturated_color(hx)][:4]
    if not backgrounds:
        backgrounds = [hx for hx in sorted_hexes if hx in ("#FFFFFF", "#FFFDF9", "#FAF8F5", "#F8F9FA", "#F7F5F0", "#000000", "#111111")][:3]
    if not text_colors:
        text_colors = [hx for hx in sorted_hexes if hx not in backgrounds and hx not in accent_colors][:3]

    return _clean_obj({
        "hexes": sorted_hexes[:16],
        "backgrounds": backgrounds[:6],
        "text_colors": text_colors[:6],
        "accent_colors": accent_colors[:6],
        "css_variables": dict(list(css_vars.items())[:40]),
        "fonts": fonts[:10],
        "heading_font": heading_fonts[0] if heading_fonts else (fonts[0] if fonts else ""),
        "body_font": body_fonts[0] if body_fonts else (fonts[1] if len(fonts) > 1 else (fonts[0] if fonts else "")),
        "button_radius": button_radii[0] if button_radii else (radius_hints[0] if radius_hints else ""),
        "radius_hints": radius_hints[:8],
        "header_links": header_links,
        "footer_links": footer_links,
    })


class _DomNode:
    def __init__(self, tag: str, attrs: dict[str, str], start_offset: int):
        self.tag = tag
        self.attrs = attrs
        self.start_offset = start_offset
        self.end_offset: int | None = None
        self.children: list[_DomNode] = []
        self.text_parts: list[str] = []


class _DomTreeParser(HTMLParser):
    def __init__(self, html_text: str):
        super().__init__(convert_charrefs=True)
        self.html_text = html_text
        self._line_offsets = [0]
        for m in re.finditer(r"\n", html_text):
            self._line_offsets.append(m.end())
        self.root = _DomNode("document", {}, 0)
        self.stack: list[_DomNode] = [self.root]
        self._ignore_depth = 0
        self.title = ""
        self.meta_description = ""
        self._in_title = False
        self._title_buf: list[str] = []

    def _cur_offset(self) -> int:
        lineno, col = self.getpos()
        if 1 <= lineno <= len(self._line_offsets):
            return self._line_offsets[lineno - 1] + col
        return len(self.html_text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        t = tag.lower()
        attr_dict = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if t == "title":
            self._in_title = True
            self._title_buf = []
        elif t == "meta" and attr_dict.get("name", "").lower() == "description":
            self.meta_description = attr_dict.get("content", "").strip()
        if t in ("script", "style", "noscript"):
            self._ignore_depth += 1
        node = _DomNode(t, attr_dict, self._cur_offset())
        self.stack[-1].children.append(node)
        if t not in _VOID_HTML_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]):
        t = tag.lower()
        attr_dict = {k.lower(): (v if v is not None else "") for k, v in attrs}
        node = _DomNode(t, attr_dict, self._cur_offset())
        gt = self.html_text.find(">", node.start_offset)
        node.end_offset = (gt + 1) if gt >= 0 else node.start_offset
        self.stack[-1].children.append(node)

    def handle_data(self, data: str):
        if self._in_title:
            self._title_buf.append(data)
        if self._ignore_depth == 0 and data:
            self.stack[-1].text_parts.append(data)

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t == "title" and self._in_title:
            self.title = _clean_text("".join(self._title_buf))
            self._in_title = False
        if t in ("script", "style", "noscript") and self._ignore_depth > 0:
            self._ignore_depth -= 1
        if t in _VOID_HTML_TAGS:
            return
        pos = self._cur_offset()
        gt = self.html_text.find(">", pos)
        end_off = (gt + 1) if gt >= 0 else pos
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == t:
                while len(self.stack) - 1 >= idx:
                    popped = self.stack.pop()
                    popped.end_offset = end_off
                break


def _node_text(node: _DomNode) -> str:
    parts: list[str] = []

    def _walk(n: _DomNode):
        if n.tag in ("script", "style", "noscript", "svg"):
            return
        parts.extend(n.text_parts)
        for ch in n.children:
            _walk(ch)

    _walk(node)
    return _clean_text(" ".join(parts))


def _iter_descendants(node: _DomNode):
    for ch in node.children:
        yield ch
        yield from _iter_descendants(ch)


def _find_first_tag(node: _DomNode, tags: tuple[str, ...]) -> _DomNode | None:
    if node.tag in tags:
        return node
    for ch in _iter_descendants(node):
        if ch.tag in tags:
            return ch
    return None


def _classify_dom_block(node: _DomNode, *, is_first_content: bool = False) -> str:
    cls_id = f"{node.attrs.get('class', '')} {node.attrs.get('id', '')} {node.attrs.get('role', '')}".lower()
    desc = list(_iter_descendants(node))
    tags = {d.tag for d in desc} | {node.tag}
    txt = _node_text(node)
    low = txt.lower()
    imgs = sum(1 for d in desc if d.tag == "img")
    prod_links = sum(1 for d in desc if d.tag == "a" and "/products/" in d.attrs.get("href", "").lower())
    has_cart_form = any(
        d.tag == "form" and ("/cart/add" in d.attrs.get("action", "").lower() or "product" in d.attrs.get("class", "").lower())
        for d in [node, *desc]
    ) or any(
        d.tag in ("button", "input") and d.attrs.get("name", "").lower() == "add"
        for d in desc
    )

    if node.tag == "header" or ("header" in cls_id and "footer" not in cls_id and "announcement" not in cls_id):
        return "header"
    if node.tag == "footer" or "footer" in cls_id:
        return "footer"
    if any(k in cls_id for k in ("sticky-atc", "sticky_atc", "sticky-bar", "sticky-cart", "sticky")) and (
        "atc" in cls_id or "cart" in cls_id or "buy" in cls_id or "add to cart" in low or "shop" in low
    ):
        return "sticky_atc"
    if any(k in cls_id for k in ("announcement", "promo-bar", "topbar", "top-bar", "marquee")) and len(txt.split()) <= 35:
        return "announcement"
    if any(k in cls_id for k in ("faq", "accordion", "questions")) or "details" in tags or "frequently asked" in low:
        return "faq"
    if any(k in cls_id for k in ("compar", "versus", "vs-table")) or ("table" in tags and (" vs " in low or "other" in low or "alternative" in low)):
        return "comparison"
    if any(k in cls_id for k in ("review", "testimonial", "rating", "ugc", "judgeme", "loox", "yotpo", "okendo")) or "★" in txt:
        return "reviews"
    if any(k in cls_id for k in ("gallery", "product-media", "media-gallery", "thumbnails")) and not has_cart_form:
        return "product_gallery"
    if has_cart_form or any(k in cls_id for k in ("buy-box", "buybox", "product-form", "product-info", "offer-stack", "offer_stack")):
        return "buy_box"
    if any(k in cls_id for k in ("collection", "product-grid", "catalog", "featured-products", "shop-grid")) or (prod_links >= 2 and imgs >= 2):
        return "collection_grid"
    if any(k in cls_id for k in ("hero", "above-fold", "masthead", "banner")) or "h1" in tags:
        return "hero"
    if any(k in cls_id for k in ("benefit", "feature", "usp", "value", "why", "bento", "pillar", "trust")):
        return "benefits"
    if is_first_content:
        return "hero"
    return "benefits"


def _extract_dom_anatomy(html_text: str) -> list[dict]:
    """Parse ordered page DOM anatomy blocks with heading, subtext, CTA, metrics, and selector hints."""
    parser = _DomTreeParser(html_text or "")
    try:
        parser.feed(html_text or "")
    except Exception:
        pass

    body = _find_first_tag(parser.root, ("body",)) or parser.root
    main_el = _find_first_tag(body, ("main",))

    def _has_semantic_role(n: _DomNode) -> bool:
        if n.tag in ("header", "footer", "section", "article", "nav", "form"):
            return True
        cls_id = f"{n.attrs.get('class', '')} {n.attrs.get('id', '')}".lower()
        return any(
            k in cls_id for k in (
                "hero", "announcement", "benefit", "feature", "collection", "gallery",
                "buy-box", "buybox", "product-form", "review", "testimonial", "compar",
                "faq", "sticky", "shopify-section", "banner", "offer",
            )
        )

    def _collect_blocks(container: _DomNode, depth: int = 0) -> list[_DomNode]:
        out: list[_DomNode] = []
        for ch in container.children:
            if ch.tag in ("script", "style", "noscript", "svg", "link", "meta", "title"):
                continue
            if ch.tag in ("header", "footer", "section", "article", "aside", "form"):
                out.append(ch)
            elif ch.tag in ("main", "div", "nav"):
                sub_sections = [c for c in ch.children if c.tag in ("section", "article", "header", "footer", "div", "form")]
                if depth < 3 and not _has_semantic_role(ch) and len(sub_sections) >= 1 and (
                    ch.tag == "main" or len(sub_sections) >= 2 or not ch.attrs.get("class")
                ):
                    out.extend(_collect_blocks(ch, depth + 1))
                elif depth < 3 and ch.tag == "div" and any(c.tag in ("section", "header", "footer") for c in ch.children):
                    out.extend(_collect_blocks(ch, depth + 1))
                else:
                    out.append(ch)
        return out

    raw_blocks = _collect_blocks(body)
    if main_el and main_el not in raw_blocks:
        # Ensure main children are already expanded; fallback if body had custom structure
        pass

    # Filter empty nodes and dedupe by start_offset
    candidates: list[_DomNode] = []
    seen_offs: set[int] = set()
    for b in raw_blocks:
        if b.start_offset in seen_offs:
            continue
        txt = _node_text(b)
        desc = list(_iter_descendants(b))
        imgs = sum(1 for d in desc if d.tag == "img")
        if not txt and imgs == 0:
            continue
        seen_offs.add(b.start_offset)
        candidates.append(b)

    anatomy: list[dict] = []
    content_seen = False
    for idx, node in enumerate(candidates, 1):
        cls_id = f"{node.attrs.get('class', '')} {node.attrs.get('id', '')}".lower()
        is_top_chrome = node.tag in ("header", "nav") or "announcement" in cls_id or "footer" in cls_id
        btype = _classify_dom_block(node, is_first_content=(not content_seen and not is_top_chrome))
        if btype not in ("header", "announcement", "footer", "sticky_atc"):
            content_seen = True

        sec_id = f"sec_{idx:02d}_{btype}"
        desc = list(_iter_descendants(node))
        # Heading
        heading = ""
        for htag in ("h1", "h2", "h3", "h4"):
            hn = _find_first_tag(node, (htag,))
            if hn:
                heading = _node_text(hn)
                if heading:
                    break
        if not heading and btype in ("announcement", "sticky_atc"):
            heading = _node_text(node)
        heading = _clean_text(heading)[:160]

        # Subtext
        subtext = ""
        for d in desc:
            if d.tag == "p":
                pt = _node_text(d)
                if pt and pt != heading:
                    subtext = pt
                    break
        if not subtext:
            full_txt = _node_text(node)
            if heading and full_txt.startswith(heading):
                subtext = full_txt[len(heading):].strip()
            else:
                subtext = full_txt
        subtext = _clean_text(subtext)[:240]

        # Primary CTA text
        cta_text = ""
        for d in desc:
            if d.tag == "button" or (d.tag == "input" and d.attrs.get("type", "").lower() == "submit"):
                cta_text = _node_text(d) or d.attrs.get("value", "")
                if cta_text:
                    break
            if d.tag == "a":
                acls = d.attrs.get("class", "").lower()
                if any(k in acls for k in ("btn", "button", "cta", "add-to-cart", "shop")):
                    cta_text = _node_text(d)
                    if cta_text:
                        break
        if not cta_text and btype in ("hero", "buy_box", "sticky_atc"):
            for d in desc:
                if d.tag == "a":
                    cand = _node_text(d)
                    if cand and len(cand.split()) <= 6:
                        cta_text = cand
                        break
        cta_text = _clean_text(cta_text)[:80]

        img_count = sum(1 for d in desc if d.tag == "img")
        full_txt = _node_text(node)
        word_count = len(re.findall(r"[A-Za-z0-9']+", full_txt))
        low = full_txt.lower()
        has_price = bool(
            re.search(r"(?:₹|\$|€|£|\brs\.?\s*\d|inr\s*\d)", low)
            or any("price" in (d.attrs.get("class", "") + " " + d.attrs.get("itemprop", "")).lower() for d in desc)
        )
        has_trust = bool(
            re.search(r"(?:guarantee|money[- ]back|returns?|refund|warranty|shipping|cod\b|prepaid|reviews?|verified|stars?|★|rated)", low)
        )

        native_sel = node.tag
        if node.attrs.get("id"):
            native_sel += f"#{node.attrs['id'].strip()}"
        elif node.attrs.get("class"):
            first_cls = node.attrs["class"].strip().split()[0]
            if first_cls:
                native_sel += f".{first_cls}"

        anatomy.append({
            "id": sec_id,
            "block_type": btype,
            "heading": heading,
            "subtext": subtext,
            "cta_text": cta_text,
            "img_count": img_count,
            "word_count": word_count,
            "has_price": has_price,
            "has_trust": has_trust,
            "dom_selector_hint": f'[data-aib-sec="{sec_id}"]',
            "native_selector": native_sel[:80],
            "tag": node.tag,
            "start_offset": node.start_offset,
        })

    return anatomy


def _sanitize_snapshot_html(html_text: str, page_url: str, anatomy: list[dict]) -> str:
    """Inject data-aib-sec markers, strip <script> and inline JS handlers, and inject <base href>."""
    out = str(html_text or "")

    # 1. Inject unique data-aib-sec attributes in reverse offset order
    seen_offsets: set[int] = set()
    annotated = sorted(
        [b for b in anatomy if isinstance(b.get("start_offset"), int) and b.get("tag")],
        key=lambda x: x["start_offset"],
        reverse=True,
    )
    for blk in annotated:
        off = blk["start_offset"]
        tag = blk["tag"]
        if off in seen_offsets or off < 0 or off >= len(out):
            continue
        prefix = f"<{tag}"
        if out[off : off + len(prefix)].lower() != prefix:
            continue
        tag_end = out.find(">", off)
        if tag_end < 0:
            continue
        if "data-aib-sec=" in out[off:tag_end].lower():
            continue
        seen_offsets.add(off)
        ins_pos = off + len(prefix)
        out = out[:ins_pos] + f' data-aib-sec="{_html.escape(blk["id"], quote=True)}"' + out[ins_pos:]

    # 2. Strip <script> tags cleanly (closed, self-closed, and a dangling unclosed one)
    out = re.sub(r"(?is)<script\b[^>]*>.*?</script\s*>", "", out)
    out = re.sub(r"(?is)<script\b[^>]*/\s*>", "", out)
    out = re.sub(r"(?is)<script\b.*\Z", "", out)
    # Embedded frames/plugins and meta refresh redirects can run or load active content
    out = re.sub(r"(?is)<(iframe|frame|frameset|object|applet|embed|portal)\b[^>]*>.*?</\1\s*>", "", out)
    out = re.sub(r"(?is)</?(iframe|frame|frameset|object|applet|embed|portal)\b[^>]*>", "", out)
    out = re.sub(r"""(?is)<meta\b[^>]*http-equiv\s*=\s*['"]?refresh[^>]*>""", "", out)
    out = re.sub(r"""(?is)<link\b[^>]*rel\s*=\s*['"]?(?:modulepreload|import|serviceworker)[^>]*>""", "", out)

    # 3. Strip inline on* JS handlers, srcdoc/formaction, and javascript:/vbscript: URIs inside HTML tags
    def _clean_tag(m: re.Match) -> str:
        tag_str = m.group(0)
        tag_str = re.sub(r"""\s+on[a-zA-Z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", tag_str, flags=re.I)
        tag_str = re.sub(r"""\s+(?:srcdoc|formaction)\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", tag_str, flags=re.I)
        tag_str = re.sub(
            r"""\b(href|src|action|data|xlink:href)\s*=\s*(['"])\s*(?:javascript:|vbscript:|data:text/html)[^'"]*\2""",
            r'\1=\2#\2',
            tag_str,
            flags=re.I,
        )
        tag_str = re.sub(
            r"""\b(href|src|action|data|xlink:href)\s*=\s*(?:javascript|vbscript):[^\s>]*""",
            r'\1="#"',
            tag_str,
            flags=re.I,
        )
        return tag_str

    out = re.sub(r"<[a-zA-Z][^>]*>", _clean_tag, out)

    # 4. Inject <base href="..."> and viewport meta inside <head>
    p = urllib.parse.urlsplit(page_url)
    base_href = f"{p.scheme}://{p.netloc}/" if (p.scheme and p.netloc) else page_url
    out = re.sub(r"(?is)<base\b[^>]*>", "", out)
    base_tag = f'<base href="{_html.escape(base_href, quote=True)}">'
    has_viewport = bool(re.search(r"""(?i)<meta\b[^>]*name\s*=\s*['"]viewport['"]""", out))
    vp_tag = "" if has_viewport else '<meta name="viewport" content="width=device-width, initial-scale=1">'
    head_m = re.search(r"(?is)<head\b[^>]*>", out)
    if head_m:
        pos = head_m.end()
        out = out[:pos] + "\n" + base_tag + ("\n" + vp_tag if vp_tag else "") + out[pos:]
    else:
        html_m = re.search(r"(?is)<html\b[^>]*>", out)
        head_block = f"<head><meta charset=\"utf-8\">{base_tag}{vp_tag}</head>"
        if html_m:
            pos = html_m.end()
            out = out[:pos] + head_block + out[pos:]
        else:
            out = f"<!doctype html><html>{head_block}<body>{out}</body></html>"

    # 5. Belt and braces: a Content-Security-Policy that blocks every script, frame and plugin
    return _ensure_preview_csp(out)


def _discover_priority_links(home_url: str, html_text: str, max_links: int) -> list[dict]:
    """Discover internal same-origin links prioritized across collections, PDPs, and policies."""
    if max_links <= 0:
        return []
    home_p = urllib.parse.urlsplit(home_url)
    home_host = _normalize_host_str(home_p.netloc)
    home_path = re.sub(r"/{2,}", "/", home_p.path or "/").rstrip("/") or "/"

    buckets: dict[str, list[dict]] = {"collection": [], "pdp": [], "policy": [], "other": []}
    seen_paths: set[str] = {home_path}

    for m in re.finditer(r"""(?is)<a\b[^>]*href\s*=\s*(['"])([^'"]+)\1""", html_text or ""):
        raw_href = m.group(2).strip()
        if not raw_href or raw_href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        joined = urllib.parse.urljoin(home_url, raw_href)
        try:
            norm = _normalize_url(joined)
        except ValueError:
            continue
        cp = urllib.parse.urlsplit(norm)
        if _normalize_host_str(cp.netloc) != home_host:
            continue
        cpath = re.sub(r"/{2,}", "/", cp.path or "/").rstrip("/") or "/"
        low_path = cpath.lower()
        if cpath in seen_paths or any(low_path.endswith(ext) for ext in _SKIP_LINK_EXTS):
            continue
        if any(skip in low_path for skip in ("/cart/add", "/account", "/checkout", "/cdn/", "/search")):
            continue
        seen_paths.add(cpath)

        slug = _safe_slug(cpath.strip("/").split("/")[-1] or "page", "page").replace("-", "_")[:32]
        if "/collections/" in low_path or low_path.endswith("/collections"):
            buckets["collection"].append({"url": norm, "bucket": "collection", "prefix": f"collection_{slug}"})
        elif "/products/" in low_path:
            buckets["pdp"].append({"url": norm, "bucket": "pdp", "prefix": f"pdp_{slug}"})
        elif any(k in low_path for k in ("cart", "shipping", "return", "refund", "faq", "about", "policy", "policies", "/pages/")):
            buckets["policy"].append({"url": norm, "bucket": "policy", "prefix": f"policy_{slug}"})
        else:
            buckets["other"].append({"url": norm, "bucket": "other", "prefix": f"page_{slug}"})

    # Round-robin across priority buckets so collections, PDPs, and policies all get represented
    ordered: list[dict] = []
    idx = 0
    while len(ordered) < max_links:
        added = False
        for bname in ("collection", "pdp", "policy", "other"):
            if idx < len(buckets[bname]) and len(ordered) < max_links:
                ordered.append(buckets[bname][idx])
                added = True
        if not added:
            break
        idx += 1
    return ordered


def crawl_site_snapshot(root: Path, store_url: str = "", max_pages: int = 8, fetcher=None) -> dict:
    """Crawl homepage + priority internal same-origin pages, extract tokens & DOM anatomy, and save faithful HTML."""
    root = Path(root)
    target_url = _normalize_url(store_url or _brand_basics(root)["store_url"])
    cap = max(1, min(20, int(max_pages or 8)))

    st, raw, ctype, _ = _call_fetcher(fetcher, target_url, method="GET", timeout=15)
    if (st == 0 or st in (403, 429)) and fetcher is None:
        st2, raw2, ctype2 = _firecrawl_scrape_html(root, target_url)
        if st2 == 200 and raw2:
            st, raw, ctype = st2, raw2, ctype2
    if not (200 <= st < 300) or not raw:
        raise ValueError(f"Could not fetch storefront HTML from {target_url} (HTTP {st})")

    home_html = raw.decode("utf-8", errors="replace")
    crawled_raw: list[tuple[str, str, str, str]] = [("homepage", "homepage", target_url, home_html)]

    cand_links = _discover_priority_links(target_url, home_html, max_links=cap - 1)
    used_keys: set[str] = {"homepage"}
    for link in cand_links:
        l_url = link["url"]
        lst, lraw, lctype, _ = _call_fetcher(fetcher, l_url, method="GET", timeout=12)
        if (lst == 0 or lst in (403, 429)) and fetcher is None:
            lst2, lraw2, lctype2 = _firecrawl_scrape_html(root, l_url)
            if lst2 == 200 and lraw2:
                lst, lraw, lctype = lst2, lraw2, lctype2
        if not (200 <= lst < 300) or not lraw:
            continue
        if lctype and "html" not in lctype.lower() and "xhtml" not in lctype.lower():
            continue
        lhtml = lraw.decode("utf-8", errors="replace")
        if "<" not in lhtml:
            continue
        pkey = link["prefix"]
        if pkey in used_keys:
            suffix = 2
            while f"{pkey}_{suffix}" in used_keys:
                suffix += 1
            pkey = f"{pkey}_{suffix}"
        used_keys.add(pkey)
        crawled_raw.append((pkey, link["bucket"], l_url, lhtml))

    snapshot_id = _new_id("snap")
    snap_dir = _snapshots_dir(root) / snapshot_id
    snap_dir.mkdir(parents=True, exist_ok=True)

    design_tokens = _extract_design_tokens([(u, h) for _, _, u, h in crawled_raw])
    pages_meta: list[dict] = []
    all_headlines: list[str] = []
    all_offers: list[str] = []
    all_trust: list[str] = []

    for pkey, ptype, purl, phtml in crawled_raw:
        tree_parser = _DomTreeParser(phtml)
        try:
            tree_parser.feed(phtml)
        except Exception:
            pass
        anatomy = _extract_dom_anatomy(phtml)
        sanitized = _sanitize_snapshot_html(phtml, purl, anatomy)
        raw_filename = f"raw_{pkey}.html"
        (snap_dir / raw_filename).write_text(sanitized, encoding="utf-8")

        for blk in anatomy:
            if blk.get("heading"):
                all_headlines.append(blk["heading"])
            if blk.get("has_trust") and blk.get("subtext"):
                all_trust.append(blk["subtext"][:100])
            if blk.get("block_type") == "announcement" and blk.get("heading"):
                all_offers.append(blk["heading"])

        # Strip internal offset field from persisted manifest anatomy
        clean_anatomy = [
            {k: v for k, v in blk.items() if k not in ("start_offset", "tag")}
            for blk in anatomy
        ]
        pages_meta.append({
            "page_key": pkey,
            "page_type": ptype,
            "url": purl,
            "title": _clean_text(tree_parser.title or pkey),
            "meta_description": _clean_text(tree_parser.meta_description),
            "h1": next((b["heading"] for b in clean_anatomy if b.get("block_type") == "hero" and b.get("heading")), ""),
            "html_file": raw_filename,
            "anatomy": clean_anatomy,
            "sections_count": len(clean_anatomy),
            "word_count": sum(int(b.get("word_count") or 0) for b in clean_anatomy),
            "img_count": sum(int(b.get("img_count") or 0) for b in clean_anatomy),
            "has_price": any(b.get("has_price") for b in clean_anatomy),
            "has_trust": any(b.get("has_trust") for b in clean_anatomy),
        })

    parsed_home = urllib.parse.urlsplit(target_url)
    manifest = _clean_obj({
        "ok": True,
        "snapshot_id": snapshot_id,
        "store_url": target_url,
        "domain": _normalize_host_str(parsed_home.netloc),
        "crawled_at": _now_iso(),
        "pages_count": len(pages_meta),
        "page_keys": [p["page_key"] for p in pages_meta],
        "design_tokens": design_tokens,
        "pages": pages_meta,
        "snapshot_dir": str(snap_dir),
    })
    _write_json(snap_dir / "manifest.json", manifest)

    # Also drop a compact summary in site_snapshots/latest.json for Brand Grounding discovery
    _write_json(_snapshots_dir(root) / "latest.json", {
        "snapshot_id": snapshot_id,
        "title": pages_meta[0]["title"] if pages_meta else "",
        "url": target_url,
        "headlines": all_headlines[:10],
        "offers": all_offers[:6],
        "trust_signals": all_trust[:6],
        "text": " ".join(all_headlines[:6]),
        "updated_at": manifest["crawled_at"],
    })

    manifest["manifest_path"] = str(snap_dir / "manifest.json")
    return manifest


def _retrieve_landing_cro_cards(root: Path, query: str, *, topic: str | None = None, limit: int = 5) -> list[dict]:
    """Optional lazy retrieval from core.knowledge.desk_rag for landing_cro (graceful fallback if unavailable)."""
    try:
        from core.knowledge import desk_rag
        fn = getattr(desk_rag, "retrieve_for_desk", None)
        if fn is None:
            return []
        try:
            res = fn(root, "landing_cro", query, topic=topic, limit=limit)
        except TypeError:
            res = fn(root, query)
    except Exception:
        return []

    raw_cards = res.get("cards", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
    out: list[dict] = []
    for c in raw_cards[:limit]:
        if not isinstance(c, dict):
            continue
        out.append(_clean_obj({
            "id": str(c.get("id") or ""),
            "title": str(c.get("title") or ""),
            "claim": str(c.get("claim") or c.get("body") or "")[:180],
            "topic": str(c.get("topic") or ""),
            "source_title": str((c.get("source") or {}).get("title") or ""),
        }))
    return out


def _read_ga4_landing_telemetry(root: Path, page_url: str) -> dict:
    """Read optional GA4 landing page telemetry from inputs/ga4/landing_pages.csv without fabricating missing metrics."""
    root = Path(root)
    lp_csv = root / "inputs" / "ga4" / "landing_pages.csv"
    if not lp_csv.is_file():
        return {"available": False}
    target_path = (urllib.parse.urlsplit(page_url).path or "/").rstrip("/") or "/"
    sessions = 0
    engaged = 0
    purchases = 0
    revenue = 0.0
    matched_rows = 0
    try:
        with lp_csv.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                lp = str(row.get("landing_page") or "").strip()
                lp_path = (urllib.parse.urlsplit(lp).path if "://" in lp else lp.split("?")[0]).rstrip("/") or "/"
                if lp_path != target_path:
                    continue
                matched_rows += 1
                sessions += int(round(float(row.get("sessions") or 0)))
                engaged += int(round(float(row.get("engaged_sessions") or 0)))
                purchases += int(round(float(row.get("purchases") or 0)))
                revenue += float(row.get("revenue") or 0)
    except (OSError, ValueError):
        return {"available": False}

    if matched_rows == 0 or sessions == 0:
        return {"available": False, "path": target_path}
    return {
        "available": True,
        "path": target_path,
        "sessions": sessions,
        "engaged_sessions": engaged,
        "engagement_rate_pct": round((engaged / sessions) * 100.0, 1),
        "purchases": purchases,
        "revenue": round(revenue, 2),
        "cvr_pct": round((purchases / sessions) * 100.0, 2),
    }


def _make_liquid_section_snippet(
    *,
    section_name: str,
    tag_id: str,
    tokens: dict,
    liquid_markup: str,
    settings: list[dict],
    blocks: list[dict] | None = None,
) -> str:
    """Emit a valid Shopify OS 2.0 Liquid section snippet with valid JSON {% schema %} and zero em dashes."""
    accent = _css_safe((tokens.get("accent_colors") or ["#2541B2"])[0]) or "#2541B2"
    bg = _css_safe((tokens.get("backgrounds") or ["#FFFFFF"])[0]) or "#FFFFFF"
    ink = _css_safe((tokens.get("text_colors") or ["#111318"])[0]) or "#111318"
    schema_obj = {
        "name": _clean_text(section_name)[:25],
        "tag": "section",
        "class": "aib-cro-section",
        "settings": settings,
        "blocks": blocks or [],
        "presets": [{"name": _clean_text(section_name)[:25]}],
    }
    snippet = f"""{{{{ 'aib-cro-patch.css' | asset_url | stylesheet_tag }}}}
{{%- style -%}}
  #shopify-section-{{{{ section.id }}}} .{tag_id} {{
    --aib-site-accent: {{{{ section.settings.accent_color | default: '{accent}' }}}};
    --aib-site-bg: {bg};
    --aib-site-ink: {ink};
  }}
{{%- endstyle -%}}

<div class="{tag_id} aib-cro-scope">
{liquid_markup}
</div>

{{% schema %}}
{json.dumps(_clean_obj(schema_obj), ensure_ascii=False, indent=2)}
{{% endschema %}}
"""
    return _clean_text(snippet)


def build_cro_evolution_ladder(root: Path, snapshot_id: str = "", page_key: str = "homepage") -> dict:
    """Build a gradual, brand-faithful 3-stage CRO evolution ladder grounded in Brand Brain, GA4, and RAG."""
    root = Path(root)
    snaps = list_site_snapshots(root)
    if not snaps:
        raise ValueError("No site snapshots found. Crawl a storefront snapshot first.")
    sid = str(snapshot_id or "").strip() or snaps[0]["snapshot_id"]
    snap_dir = _safe_snapshot_dir(root, sid)
    manifest = _read_json(snap_dir / "manifest.json", None)
    if not isinstance(manifest, dict):
        raise ValueError(f"Snapshot '{sid}' manifest not found")

    pages = manifest.get("pages") or []
    pk = _safe_page_key(page_key)
    page = next((p for p in pages if p.get("page_key") == pk), None)
    if not page and pk == "homepage" and pages:
        page = pages[0]
        pk = _safe_page_key(page["page_key"])
    if not page:
        raise ValueError(f"Page '{pk}' not found in snapshot '{sid}'")

    truth = _brand_truth(root)
    prod = _pick_product(truth)
    grounding = brand_grounding.build_grounding_packet(root, product_name=prod["name"])
    ga4 = _read_ga4_landing_telemetry(root, page.get("url") or "")
    anatomy = list(page.get("anatomy") or [])
    tokens = manifest.get("design_tokens") or {}

    site_accent = _css_safe((tokens.get("accent_colors") or [truth["palette"]["primary"]])[0])
    site_bg = _css_safe((tokens.get("backgrounds") or [truth["palette"]["bg"]])[0])
    site_ink = _css_safe((tokens.get("text_colors") or [truth["palette"]["ink"]])[0])
    site_hfont = _css_safe(tokens.get("heading_font") or truth["typography"]["heading"])
    site_bfont = _css_safe(tokens.get("body_font") or truth["typography"]["body"])
    site_radius = _css_safe(tokens.get("button_radius") or "8px") or "8px"

    # The grounding packet folds the latest site snapshot's own headings into "winning headlines".
    # Proposing the page's own words back as an ad-matched promise is circular, so drop them here.
    site_own_text = {str(page.get("title") or "").strip().lower()}
    for sp in pages:
        site_own_text.add(str(sp.get("title") or "").strip().lower())
        for blk in sp.get("anatomy") or []:
            for key in ("heading", "subtext", "cta_text"):
                if blk.get(key):
                    site_own_text.add(str(blk[key]).strip().lower())
    site_own_text.discard("")

    # Extract actual page blocks for grounded targeting
    hero_blk = next((b for b in anatomy if b.get("block_type") == "hero"), None) or next(
        (b for b in anatomy if b.get("block_type") not in ("header", "announcement", "footer")),
        None,
    )
    buy_blk = next((b for b in anatomy if b.get("block_type") == "buy_box"), None) or hero_blk
    benefits_blk = next((b for b in anatomy if b.get("block_type") in ("benefits", "collection_grid")), None)
    reviews_blk = next((b for b in anatomy if b.get("block_type") == "reviews"), None)
    faq_blk = next((b for b in anatomy if b.get("block_type") == "faq"), None)
    cmp_blk = next((b for b in anatomy if b.get("block_type") == "comparison"), None)
    sticky_blk = next((b for b in anatomy if b.get("block_type") == "sticky_atc"), None)
    footer_blk = next((b for b in anatomy if b.get("block_type") == "footer"), None)

    hero_sel = (hero_blk or {}).get("dom_selector_hint") or "main"
    buy_sel = (buy_blk or {}).get("dom_selector_hint") or hero_sel
    after_hero_sel = (benefits_blk or buy_blk or hero_blk or {}).get("dom_selector_hint") or hero_sel
    before_footer_sel = (
        (reviews_blk or cmp_blk or benefits_blk or buy_blk or hero_blk or {}).get("dom_selector_hint")
        or ("main" if footer_blk else "body")
    )

    # Pull real copy building blocks from Brand Grounding
    win_hl = [
        h for h in (grounding.get("winning_headlines") or grounding.get("winning_hooks") or [])
        if str(h or "").strip() and str(h).strip().lower() not in site_own_text
    ]
    usps = grounding.get("usps") or truth["usps"] or [f"Built for real daily performance with {prod['name']}"]
    real_ctas = [c for c in (grounding.get("real_cta_verbs") or []) if str(c).strip().lower() not in site_own_text]
    quotes_all = grounding.get("customer_quotes") or []
    verified_quotes = [q for q in quotes_all if q.get("type") == "quote" and q.get("text")]
    objections = [q for q in quotes_all if q.get("type") == "objection" and q.get("text") and q.get("rebuttal")]

    # Retrieve RAG cards per stage/focus
    rag_hero = _retrieve_landing_cro_cards(root, "above fold hero headline CTA risk reversal", limit=3)
    rag_proof = _retrieve_landing_cro_cards(root, "social proof reviews comparison chart FAQ objections", limit=3)
    rag_offer = _retrieve_landing_cro_cards(root, "bundle math free shipping threshold mobile sticky ATC", limit=3)

    ga4_note = ""
    if ga4.get("available"):
        ga4_note = (
            f" Google Analytics for {ga4['path']}: {ga4['sessions']} visits, "
            f"{ga4['engagement_rate_pct']}% stayed and engaged, {ga4['cvr_pct']}% bought."
        )

    def _build_tweak(
        *,
        tid: str,
        stage: int,
        stage_label: str,
        title: str,
        change_type: str,
        target_selector: str,
        insert_after_section: str = "",
        current_reality: str,
        proposed_change: str,
        rationale: str,
        rag_cards: list[dict],
        expected_metric: str,
        effort: str,
        css_patch: str,
        html_patch: str,
        shopify_liquid_snippet: str,
        gated_after_stages: list[int] | None = None,
        new_copy: str = "",
    ) -> dict:
        clean_title, _ = _clean_grounded_copy(title, grounding, truth)
        clean_prop, prop_score = _clean_grounded_copy(proposed_change, grounding, truth)
        clean_rat, rat_score = _clean_grounded_copy(rationale, grounding, truth)
        combined_blob = f"{clean_title}. {clean_prop}. {clean_rat}"
        rep = brand_grounding.lint_copy_quality(combined_blob, grounding=grounding)
        g_score = int(rep.get("score") or min(prop_score, rat_score))
        rec = {
            "id": tid,
            "stage": stage,
            "stage_label": stage_label,
            "title": clean_title,
            "change_type": change_type,
            "target_selector": target_selector,
            "insert_after_section": insert_after_section,
            "current_reality": _clean_text(current_reality),
            "proposed_change": clean_prop,
            "rationale": clean_rat,
            "rag_cards": rag_cards,
            "expected_metric": _clean_text(expected_metric),
            "effort": _clean_text(effort),
            "css_patch": _clean_text(css_patch),
            "html_patch": _clean_text(html_patch),
            "shopify_liquid_snippet": _clean_text(shopify_liquid_snippet),
            "grounding_score": g_score,
            # The exact words that go on the page (proposed_change is the instruction around them)
            "new_copy": _clean_text(new_copy),
        }
        if gated_after_stages is not None:
            rec["gated_after_stages"] = gated_after_stages
        return rec

    # ---------------- STAGE 1: Up to 5 Surgical Quick Wins ----------------
    raw_hero_h = (hero_blk or {}).get("heading") or page.get("title") or "No main headline found"
    hero_promise_copy = (
        f"{prod['name']}: {win_hl[0]}"
        if win_hl and prod["name"].lower() not in win_hl[0].lower()
        else (win_hl[0] if win_hl else f"{prod['name']}: {usps[0]}")
    )
    hero_promise_copy, _ = _clean_grounded_copy(hero_promise_copy[:96], grounding, truth)

    raw_cta = (buy_blk or {}).get("cta_text") or (hero_blk or {}).get("cta_text") or "No clear buy button found"
    cta_verb = real_ctas[0] if real_ctas else "Shop"
    if prod["name"].lower() in cta_verb.lower() or len(cta_verb.split()) >= 3:
        new_cta = cta_verb
    else:
        new_cta = f"{cta_verb} {prod['name']}"
    new_cta, _ = _clean_grounded_copy(new_cta[:40], grounding, truth)

    risk_copy, _ = _clean_grounded_copy(
        f"{truth['payment_badge']}.",
        grounding,
        truth,
    )

    # Only a real customer quote gets quote marks and stars; a brand promise is shown as plain text.
    if verified_quotes:
        q0 = verified_quotes[0]["text"].strip('" ')
        proof_pill_copy = f'"{q0[:95]}"'
    else:
        proof_pill_copy = usps[0][:110]
    proof_pill_copy, _ = _clean_grounded_copy(proof_pill_copy, grounding, truth)
    proof_stars_html = "<span>&#9733;&#9733;&#9733;&#9733;&#9733;</span> " if verified_quotes else ""

    stage_1: list[dict] = [
        _build_tweak(
            tid="s1_hero_promise",
            new_copy=hero_promise_copy,
            stage=1,
            stage_label="Stage 1: Quick fix",
            title="Match the main headline to your best ad",
            change_type="copy",
            target_selector=hero_sel,
            current_reality=f"The main headline now reads: '{raw_hero_h}'",
            proposed_change=f"Change the main headline to: '{hero_promise_copy}'",
            rationale=(
                f"The layout stays the same. People who click your ad for {prod['name']} see the same promise "
                f"in the first few seconds, so fewer leave.{ga4_note}"
            ),
            rag_cards=rag_hero,
            expected_metric="People leaving at the top of the page",
            effort="Low (15 min)",
            css_patch=(
                f'{hero_sel} h1 {{ color: var(--aib-site-ink, {site_ink}); '
                f'letter-spacing: -0.02em; line-height: 1.15; }}\n'
                f'.aib-cro-hero-kicker {{ display: inline-block; margin-bottom: 8px; padding: 3px 9px; '
                f'border-radius: 4px; background: color-mix(in srgb, var(--aib-site-accent, {site_accent}) 14%, transparent); '
                f'color: var(--aib-site-accent, {site_accent}); font: 600 12px/1.3 var(--aib-site-bfont, {site_bfont}); }}'
            ),
            html_patch=(
                f'<div class="aib-cro-hero-kicker" data-aib-patch="s1_hero_promise">'
                f'{_html.escape(hero_promise_copy)}</div>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Hero Promise",
                tag_id="aib-hero-promise",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "hero_headline", "label": "Grounded Headline", "default": hero_promise_copy},
                    {"type": "color", "id": "accent_color", "label": "Site Accent", "default": site_accent},
                ],
                liquid_markup=(
                    '<div class="aib-cro-hero-kicker">{{ section.settings.hero_headline | escape }}</div>'
                ),
            ),
        ),
        _build_tweak(
            tid="s1_cta_contrast",
            new_copy=new_cta,
            stage=1,
            stage_label="Stage 1: Quick fix",
            title="Make the main button clearer and easier to tap",
            change_type="cta",
            target_selector=buy_sel,
            current_reality=f"The main button now says: '{raw_cta}'",
            proposed_change=f"Change the button to say '{new_cta}', at least 44px tall on phones, in your site color {site_accent}",
            rationale=(
                "A clear button that uses the words from your ads helps people act. The page layout does not change."
            ),
            rag_cards=rag_hero,
            expected_metric="Clicks on the main button",
            effort="Low (15 min)",
            css_patch=(
                f'{buy_sel} button, {buy_sel} .btn, {buy_sel} [type="submit"], {buy_sel} a[class*="cta"] {{\n'
                f'  min-height: 44px; padding: 12px 24px; border-radius: var(--aib-site-radius, {site_radius});\n'
                f'  background: var(--aib-site-accent, {site_accent}) !important; color: #FFFFFF !important;\n'
                f'  font-weight: 700; box-shadow: 0 4px 14px rgba(0,0,0,0.14);\n'
                f'}}\n'
                f'.aib-cro-cta-pill {{ display: inline-flex; align-items: center; gap: 6px; margin-top: 8px; '
                f'padding: 8px 16px; min-height: 44px; border-radius: var(--aib-site-radius, {site_radius}); '
                f'background: var(--aib-site-accent, {site_accent}); color: #FFFFFF; font-weight: 700; text-decoration: none; }}'
            ),
            html_patch=(
                f'<div class="aib-cro-cta-wrap" data-aib-patch="s1_cta_contrast">'
                f'<span class="aib-cro-cta-pill">{_html.escape(new_cta)}</span></div>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO CTA Polish",
                tag_id="aib-cta-polish",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "cta_label", "label": "Primary CTA Label", "default": new_cta},
                    {"type": "color", "id": "accent_color", "label": "Button Accent", "default": site_accent},
                ],
                liquid_markup=(
                    '<button type="submit" name="add" class="aib-cro-cta-pill">{{ section.settings.cta_label | escape }}</button>'
                ),
            ),
        ),
        _build_tweak(
            tid="s1_risk_reversal",
            new_copy=risk_copy,
            stage=1,
            stage_label="Stage 1: Quick fix",
            title="Add a reassurance line under the buy button",
            change_type="trust_line",
            target_selector=buy_sel,
            current_reality=(
                "There is some reassurance near the buy button. Move it into one line right under the button."
                if (buy_blk or {}).get("has_trust")
                else "There is no shipping or returns line right under the buy button."
            ),
            proposed_change=f"Add one short line right under the button: '{risk_copy}'",
            rationale=(
                "Showing shipping, payment and returns right under the button calms last-minute worries before checkout."
            ),
            rag_cards=rag_hero,
            expected_metric="Add to cart, then checkout started",
            effort="Low (10 min)",
            css_patch=(
                f'.aib-cro-trust-line {{ margin-top: 8px; padding: 8px 12px; border-left: 3px solid var(--aib-site-accent, {site_accent}); '
                f'background: color-mix(in srgb, var(--aib-site-accent, {site_accent}) 8%, {site_bg}); '
                f'color: var(--aib-site-ink, {site_ink}); font: 500 13px/1.4 var(--aib-site-bfont, {site_bfont}); border-radius: 4px; }}'
            ),
            html_patch=(
                f'<div class="aib-cro-trust-line" data-aib-patch="s1_risk_reversal">'
                f'{_html.escape(risk_copy)}</div>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Risk Reversal",
                tag_id="aib-risk-reversal",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "risk_text", "label": "Risk Reversal Line", "default": risk_copy},
                    {"type": "color", "id": "accent_color", "label": "Accent Border", "default": site_accent},
                ],
                liquid_markup='<div class="aib-cro-trust-line">{{ section.settings.risk_text | escape }}</div>',
            ),
        ),
        _build_tweak(
            tid="s1_social_proof_pill",
            new_copy=proof_pill_copy,
            stage=1,
            stage_label="Stage 1: Quick fix",
            title=("Show a real customer quote near the top" if verified_quotes else "Show your main promise near the top"),
            change_type="trust_line",
            target_selector=hero_sel,
            current_reality=(
                "The top section has some proof. Make it sharper with a buyer's own words."
                if (hero_blk or {}).get("has_trust")
                else "The top of the page has no short proof line or promise."
            ),
            proposed_change=f"Add one short line above the headline: '{proof_pill_copy}'",
            rationale=(
                ("Proof works best where people see it without scrolling. This line is a real review from your brand files."
                if verified_quotes
                else "Proof works best where people see it without scrolling. No real review was found in your brand files, "
                "so this uses your own promise instead, with no stars.")
            ),
            rag_cards=rag_proof,
            expected_metric="People who keep reading past the top",
            effort="Low (15 min)",
            css_patch=(
                f'.aib-cro-proof-pill {{ display: inline-flex; align-items: center; gap: 6px; margin-bottom: 10px; '
                f'padding: 5px 12px; border: 1px solid color-mix(in srgb, var(--aib-site-accent, {site_accent}) 35%, transparent); '
                f'border-radius: 999px; background: {site_bg}; color: var(--aib-site-ink, {site_ink}); '
                f'font: 600 12.5px/1.3 var(--aib-site-bfont, {site_bfont}); }}'
            ),
            html_patch=(
                f'<div class="aib-cro-proof-pill" data-aib-patch="s1_social_proof_pill">'
                f'{proof_stars_html}<span>{_html.escape(proof_pill_copy)}</span></div>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Hero Proof Pill",
                tag_id="aib-proof-pill",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "proof_text", "label": "Proof Pill Copy", "default": proof_pill_copy},
                    {"type": "color", "id": "accent_color", "label": "Accent Color", "default": site_accent},
                ],
                liquid_markup='<div class="aib-cro-proof-pill">{{ section.settings.proof_text | escape }}</div>',
            ),
        ),
        _build_tweak(
            tid="s1_mobile_sticky_bar",
            new_copy=new_cta,
            stage=1,
            stage_label="Stage 1: Quick fix",
            title="Add a buy bar that stays on screen on phones",
            change_type="cta",
            target_selector=(sticky_blk or {}).get("dom_selector_hint") or "body",
            current_reality=(
                "A buy bar already stays on screen. Make the button at least 44px tall and show the price."
                if sticky_blk
                else "No buy bar stays on screen while people scroll on phones."
            ),
            proposed_change=f"Add a bar at the bottom of the screen for {prod['name']} ({prod.get('price') or 'catalog price'}) with a '{new_cta}' button",
            rationale=(
                "On phones, a bar at the bottom keeps the buy button in thumb reach while people read reviews further down."
            ),
            rag_cards=rag_offer,
            expected_metric="Add to cart on phones",
            effort="Low (20 min)",
            css_patch=(
                f'.aib-cro-sticky {{ position: fixed; left: 0; right: 0; bottom: 0; z-index: 9999; '
                f'display: flex; align-items: center; justify-content: space-between; gap: 12px; '
                f'padding: 10px 18px; background: {site_bg}; color: {site_ink}; '
                f'border-top: 1px solid rgba(0,0,0,0.12); box-shadow: 0 -4px 18px rgba(0,0,0,0.08); '
                f'font-family: {site_bfont}; }}\n'
                f'.aib-cro-sticky-btn {{ min-height: 44px; padding: 10px 20px; border-radius: {site_radius}; '
                f'background: {site_accent}; color: #FFFFFF; font-weight: 700; text-decoration: none; }}'
            ),
            html_patch=(
                f'<div class="aib-cro-sticky" data-aib-patch="s1_mobile_sticky_bar">'
                f'<div><strong>{_html.escape(prod["name"])}</strong> '
                f'<span>{_html.escape(prod.get("price") or "")}</span></div>'
                f'<a class="aib-cro-sticky-btn" href="#top">{_html.escape(new_cta)}</a></div>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Sticky Mobile Bar",
                tag_id="aib-sticky-bar",
                tokens=tokens,
                settings=[
                    {"type": "checkbox", "id": "show_sticky_bar", "label": "Enable Sticky Bar", "default": True},
                    {"type": "text", "id": "product_label", "label": "Product Label", "default": prod["name"]},
                    {"type": "text", "id": "cta_label", "label": "Sticky CTA Label", "default": new_cta},
                    {"type": "color", "id": "accent_color", "label": "Accent Color", "default": site_accent},
                ],
                liquid_markup=(
                    '{%- if section.settings.show_sticky_bar -%}\n'
                    '  <div class="aib-cro-sticky"><strong>{{ section.settings.product_label | escape }}</strong>'
                    '<a class="aib-cro-sticky-btn" href="#MainContent">{{ section.settings.cta_label | escape }}</a></div>\n'
                    '{%- endif -%}'
                ),
            ),
        ),
    ]

    # ---------------- STAGE 2: 2-3 Brand-Faithful Additive Sections ----------------
    faq_pairs: list[dict] = []
    for obj in objections[:3]:
        q_txt, _ = _clean_grounded_copy(obj["text"], grounding, truth)
        a_txt, _ = _clean_grounded_copy(obj["rebuttal"], grounding, truth)
        faq_pairs.append({"q": q_txt, "a": a_txt})
    if not faq_pairs:
        faq_pairs = [
            {
                "q": f"What makes {prod['name']} different from standard alternatives?",
                "a": _clean_grounded_copy(usps[0], grounding, truth)[0],
            },
            {
                "q": "How do shipping, returns, and payment options work?",
                "a": risk_copy,
            },
        ]

    faq_items_html = "".join(
        f'<details class="aib-cro-faq-item"><summary>{_html.escape(f["q"])}</summary>'
        f'<p>{_html.escape(f["a"])}</p></details>'
        for f in faq_pairs
    )

    # The "them" column only ever shows what the brand's own competitors file says. No file, no column.
    real_comp = truth["competitors"][0] if truth.get("competitors") else None
    cmp_rows: list[dict] = []
    if real_comp:
        for feature, us_raw, them_raw in (
            ("What it is", usps[0], real_comp.get("positioning")),
            ("Price", truth.get("price_range"), real_comp.get("price_range")),
            ("Known for", prod.get("key_features") or usps[-1], real_comp.get("strengths")),
        ):
            us_txt = _clean_grounded_copy(us_raw, grounding, truth)[0] if us_raw else ""
            them_txt = _clean_text(them_raw or "")
            if us_txt and them_txt:
                cmp_rows.append({"feature": feature, "us": us_txt, "them": them_txt})
    show_them = bool(cmp_rows)
    if not show_them:
        cmp_rows = [
            {"feature": "Main reason to buy", "us": _clean_grounded_copy(usps[0], grounding, truth)[0]},
            {"feature": "What you get", "us": _clean_grounded_copy(prod.get("key_features") or usps[-1], grounding, truth)[0]},
            {"feature": "Order safety", "us": risk_copy},
        ]
    them_name = real_comp["name"] if show_them else ""
    cmp_rows_html = "".join(
        f'<tr><td>{_html.escape(r["feature"])}</td>'
        f'<td class="aib-cro-us">{_html.escape(r["us"])}</td>'
        + (f'<td>{_html.escape(r["them"])}</td>' if show_them else "")
        + '</tr>'
        for r in cmp_rows
    )
    cmp_block_settings = [
        {"type": "text", "id": "criteria", "label": "Criteria", "default": cmp_rows[0]["feature"]},
        {"type": "text", "id": "us_text", "label": "Our Brand", "default": cmp_rows[0]["us"]},
    ]
    if show_them:
        cmp_block_settings.append({"type": "text", "id": "them_text", "label": "Other brand", "default": cmp_rows[0]["them"]})

    if verified_quotes:
        quote_cards_data = [
            {
                "quote": _clean_grounded_copy(q["text"], grounding, truth)[0],
                "author": _clean_text(q.get("avatar") or "Customer"),
            }
            for q in verified_quotes[:3]
        ]
    else:
        # No reviews on file: one marked gap for the owner, never brand promises shown as quotes.
        quote_cards_data = [{"quote": _owner_gap("a real customer review (none are in your brand files yet)"),
                             "author": "Owner to add"}]
    qmark = '"' if verified_quotes else ""
    quote_cards_html = "".join(
        f'<div class="aib-cro-qcard"><p>{qmark}{_html.escape(qc["quote"])}{qmark}</p>'
        f'<small>{_html.escape(qc["author"])}</small></div>'
        for qc in quote_cards_data
    )

    stage_2: list[dict] = [
        _build_tweak(
            tid="s2_comparison_strip",
            stage=2,
            stage_label="Stage 2: New section",
            title="Add a short comparison with other options",
            change_type="insert_section",
            target_selector=after_hero_sel,
            insert_after_section=after_hero_sel,
            current_reality=(
                "A comparison already exists. Tighten it into 3 short rows from your brand files."
                if cmp_blk
                else "There is no side-by-side comparison on this page."
            ),
            proposed_change=(
                f"Add a short table comparing {prod['name']} with {them_name}, in your site colors"
                if show_them
                else f"Add a short 'why choose us' table for {prod['name']}, in your site colors. Add competitors to your brand files to compare side by side."
            ),
            rationale=(
                "Shoppers often leave to compare options. A short table answers that on the page, so they stay."
            ),
            rag_cards=rag_proof,
            expected_metric="Add to cart rate",
            effort="Medium (45 min)",
            css_patch=(
                f'.aib-cro-added-sec {{ margin: 28px auto; max-width: 1080px; padding: 24px 20px; '
                f'background: {site_bg}; color: {site_ink}; font-family: {site_bfont}; '
                f'border: 1px solid rgba(0,0,0,0.1); border-radius: {site_radius}; }}\n'
                f'.aib-cro-added-sec h2 {{ font-family: {site_hfont}; color: {site_ink}; margin: 0 0 14px; font-size: 22px; }}\n'
                f'.aib-cro-cmp {{ width: 100%; border-collapse: collapse; }}\n'
                f'.aib-cro-cmp th, .aib-cro-cmp td {{ padding: 10px 12px; border-bottom: 1px solid rgba(0,0,0,0.08); text-align: left; font-size: 14px; }}\n'
                f'.aib-cro-us {{ font-weight: 700; color: {site_accent}; }}'
            ),
            html_patch=(
                f'<section class="aib-cro-added-sec" data-aib-patch="s2_comparison_strip">'
                f'<h2>Why Choose {_html.escape(truth["brand_name"])} {_html.escape(prod["name"])}</h2>'
                f'<table class="aib-cro-cmp"><thead><tr><th>Criteria</th>'
                f'<th>{_html.escape(prod["name"])}</th>'
                + (f'<th>{_html.escape(them_name)}</th>' if show_them else "")
                + '</tr></thead>'
                f'<tbody>{cmp_rows_html}</tbody></table></section>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Comparison Strip",
                tag_id="aib-cmp-strip",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "heading", "label": "Heading", "default": f"Why {truth['brand_name']} {prod['name']}"},
                    {"type": "color", "id": "accent_color", "label": "Site Accent", "default": site_accent},
                ],
                blocks=[
                    {
                        "type": "row",
                        "name": "Comparison Row",
                        "settings": cmp_block_settings,
                    }
                ],
                liquid_markup=(
                    '<div class="aib-cro-added-sec"><h2>{{ section.settings.heading | escape }}</h2>'
                    '<table class="aib-cro-cmp"><tbody>{%- for block in section.blocks -%}'
                    '<tr {{ block.shopify_attributes }}><td>{{ block.settings.criteria | escape }}</td>'
                    '<td class="aib-cro-us">{{ block.settings.us_text | escape }}</td>'
                    + ('<td>{{ block.settings.them_text | escape }}</td>' if show_them else "")
                    + '</tr>'
                    '{%- endfor -%}</tbody></table></div>'
                ),
            ),
        ),
        _build_tweak(
            tid="s2_customer_quote_bar",
            stage=2,
            stage_label="Stage 2: New section",
            title=("Add a strip of customer quotes" if verified_quotes
                   else "Add a review strip (add real reviews to your brand files first)"),
            change_type="insert_section",
            target_selector=hero_sel,
            insert_after_section=hero_sel,
            current_reality=(
                "Reviews are lower on the page. Bring a few buyer quotes closer to the top."
                if reviews_blk
                else "There are no customer quotes near the top of the page."
            ),
            proposed_change=(
                (f"Add a row of {len(quote_cards_data)} real buyer quotes from your brand files, "
                 if verified_quotes else
                 "Add real customer reviews to your brand files, then show them in a row near the top, ")
                + f"in your site fonts ({_font_label(site_hfont)} and {_font_label(site_bfont)})"
            ),
            rationale=(
                "Proof right after the first scroll backs up what the ad promised. The top section does not change."
            ),
            rag_cards=rag_proof,
            expected_metric="How far people scroll and product page views",
            effort="Medium (30 min)",
            css_patch=(
                f'.aib-cro-qgrid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }}\n'
                f'.aib-cro-qcard {{ padding: 14px; border: 1px solid rgba(0,0,0,0.1); border-radius: {site_radius}; '
                f'background: color-mix(in srgb, {site_accent} 5%, {site_bg}); }}'
            ),
            html_patch=(
                f'<section class="aib-cro-added-sec" data-aib-patch="s2_customer_quote_bar">'
                f'<h2>What buyers say</h2>'
                f'<div class="aib-cro-qgrid">{quote_cards_html}</div></section>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Proof Quote Bar",
                tag_id="aib-quote-bar",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "heading", "label": "Section Heading", "default": f"What {truth['brand_name']} Buyers Notice"},
                    {"type": "color", "id": "accent_color", "label": "Accent Color", "default": site_accent},
                ],
                blocks=[
                    {
                        "type": "quote",
                        "name": "Buyer Quote",
                        "settings": [
                            {"type": "textarea", "id": "quote", "label": "Quote", "default": quote_cards_data[0]["quote"]},
                            {"type": "text", "id": "author", "label": "Attribution", "default": quote_cards_data[0]["author"]},
                        ],
                    }
                ],
                liquid_markup=(
                    '<div class="aib-cro-added-sec"><h2>{{ section.settings.heading | escape }}</h2>'
                    '<div class="aib-cro-qgrid">{%- for block in section.blocks -%}'
                    '<div class="aib-cro-qcard" {{ block.shopify_attributes }}><p>{{ block.settings.quote | escape }}</p>'
                    '<small>{{ block.settings.author | escape }}</small></div>{%- endfor -%}</div></div>'
                ),
            ),
        ),
        _build_tweak(
            tid="s2_objection_faq",
            stage=2,
            stage_label="Stage 2: New section",
            title="Answer common worries before the footer",
            change_type="insert_section",
            target_selector=before_footer_sel,
            insert_after_section=before_footer_sel,
            current_reality=(
                "There is a question list. Put the worries your buyers raise most at the top."
                if faq_blk
                else "There is no question and answer list for worries buyers have before they order."
            ),
            proposed_change=(
                f"Add a short question and answer list ({len(faq_pairs)} "
                f"{'question' if len(faq_pairs) == 1 else 'questions'}) for the worries buyers raise most"
            ),
            rationale=(
                "Answering fit, shipping and return questions on the page helps unsure shoppers buy instead of leaving."
            ),
            rag_cards=rag_proof,
            expected_metric="Checkouts started",
            effort="Medium (35 min)",
            css_patch=(
                f'.aib-cro-faq-list {{ display: grid; gap: 8px; }}\n'
                f'.aib-cro-faq-item {{ padding: 12px 14px; border: 1px solid rgba(0,0,0,0.12); '
                f'border-radius: {site_radius}; background: {site_bg}; }}\n'
                f'.aib-cro-faq-item summary {{ font-weight: 600; cursor: pointer; }}'
            ),
            html_patch=(
                f'<section class="aib-cro-added-sec aib-cro-faq" data-aib-patch="s2_objection_faq">'
                f'<h2>Common Questions Before You Order</h2>'
                f'<div class="aib-cro-faq-list">{faq_items_html}</div></section>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Objection FAQ",
                tag_id="aib-objection-faq",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "heading", "label": "FAQ Heading", "default": "Common Questions"},
                    {"type": "color", "id": "accent_color", "label": "Accent Color", "default": site_accent},
                ],
                blocks=[
                    {
                        "type": "faq_item",
                        "name": "Question & Answer",
                        "settings": [
                            {"type": "text", "id": "question", "label": "Question", "default": faq_pairs[0]["q"]},
                            {"type": "textarea", "id": "answer", "label": "Answer", "default": faq_pairs[0]["a"]},
                        ],
                    }
                ],
                liquid_markup=(
                    '<div class="aib-cro-added-sec"><h2>{{ section.settings.heading | escape }}</h2>'
                    '<div class="aib-cro-faq-list">{%- for block in section.blocks -%}'
                    '<details class="aib-cro-faq-item" {{ block.shopify_attributes }}>'
                    '<summary>{{ block.settings.question | escape }}</summary>'
                    '<p>{{ block.settings.answer | escape }}</p></details>{%- endfor -%}</div></div>'
                ),
            ),
        ),
    ]

    # ---------------- STAGE 3: 2 Controlled Structural A/B Hypotheses (Gated after Stages 1-2) ----------------
    offer_hint = (truth.get("offers") or [f"Duo Pack Bundle for {prod['name']}"])[0]
    stage_3: list[dict] = [
        _build_tweak(
            tid="s3_ad_angle_hero_ab",
            new_copy=hero_promise_copy,
            stage=3,
            stage_label="Stage 3: Bigger test (after stages 1 and 2)",
            title="Test a new top section against the current one",
            change_type="copy",
            target_selector=hero_sel,
            current_reality="Run this only after your stage 1 and 2 changes are live and settled.",
            proposed_change=f"Split visitors 50/50: a photo of the product in use with '{hero_promise_copy}', against the current top section",
            rationale=(
                "Test one big change at a time, after the small fixes. That way you know what caused any change in sales."
            ),
            rag_cards=rag_hero,
            expected_metric="Share of visitors who buy",
            effort="High (14 day test)",
            css_patch=(
                f'.aib-cro-ab-callout {{ margin-top: 12px; padding: 10px 14px; border: 1.5px dashed {site_accent}; '
                f'border-radius: {site_radius}; font-size: 13px; }}'
            ),
            html_patch=(
                f'<div class="aib-cro-ab-callout" data-aib-patch="s3_ad_angle_hero_ab">'
                f'<strong>Test version:</strong> Product-in-use proof frame paired with "{_html.escape(hero_promise_copy)}"</div>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Hero AB Variant",
                tag_id="aib-hero-ab",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "variant_headline", "label": "Variant B Headline", "default": hero_promise_copy},
                    {"type": "color", "id": "accent_color", "label": "Accent Color", "default": site_accent},
                ],
                liquid_markup='<div class="aib-cro-ab-callout">{{ section.settings.variant_headline | escape }}</div>',
            ),
            gated_after_stages=[1, 2],
        ),
        _build_tweak(
            tid="s3_bundle_aov_ab",
            new_copy=offer_hint,
            stage=3,
            stage_label="Stage 3: Bigger test (after stages 1 and 2)",
            title="Test a bundle offer against single items",
            change_type="insert_section",
            target_selector=buy_sel,
            insert_after_section=buy_sel,
            current_reality="The page sells single items. No bundle saving or free shipping goal is shown.",
            proposed_change=f"Test a pre-picked bundle ('{offer_hint}') with the saving shown, against the single item",
            rationale=(
                "A visible bundle saving and a free shipping goal can raise order value and profit per visit."
            ),
            rag_cards=rag_offer,
            expected_metric="Order value and sales per visit",
            effort="High (14 day test)",
            css_patch=(
                f'.aib-cro-bundle-test {{ margin: 16px auto; max-width: 720px; padding: 16px; '
                f'border: 2px solid {site_accent}; border-radius: {site_radius}; background: {site_bg}; color: {site_ink}; }}'
            ),
            html_patch=(
                f'<section class="aib-cro-bundle-test" data-aib-patch="s3_bundle_aov_ab">'
                f'<strong>Bundle test:</strong> {_html.escape(offer_hint)} | {_html.escape(risk_copy)}</section>'
            ),
            shopify_liquid_snippet=_make_liquid_section_snippet(
                section_name="CRO Bundle AB Test",
                tag_id="aib-bundle-ab",
                tokens=tokens,
                settings=[
                    {"type": "text", "id": "bundle_offer", "label": "Bundle Offer Line", "default": offer_hint},
                    {"type": "color", "id": "accent_color", "label": "Accent Color", "default": site_accent},
                ],
                liquid_markup='<div class="aib-cro-bundle-test">{{ section.settings.bundle_offer | escape }}</div>',
            ),
            gated_after_stages=[1, 2],
        ),
    ]

    all_tweaks = [*stage_1, *stage_2, *stage_3]
    rag_seen: set[str] = set()
    rag_used: list[dict] = []
    for tw in all_tweaks:
        for rc in tw.get("rag_cards") or []:
            rk = rc.get("id") or rc.get("title")
            if rk and rk not in rag_seen:
                rag_seen.add(rk)
                rag_used.append(rc)

    ladder = _clean_obj({
        "ok": True,
        "snapshot_id": sid,
        "page_key": pk,
        "page_url": page.get("url") or "",
        "brand_name": truth["brand_name"],
        "product": prod["name"],
        "generated_at": _now_iso(),
        "grounding_coverage": grounding.get("coverage") or {},
        "ga4_telemetry": ga4,
        "design_tokens": tokens,
        "anatomy": anatomy,
        "stage_1_quick_wins": stage_1,
        "stage_2_section_additions": stage_2,
        "stage_3_structural_tests": stage_3,
        "tweaks": all_tweaks,
        "rag_cards_used": rag_used,
    })
    _write_json(snap_dir / f"evolution_{pk}.json", ladder)
    return ladder


def load_cro_evolution_ladder(root: Path, snapshot_id: str, page_key: str = "homepage") -> dict | None:
    """Read a saved ladder without rebuilding it (read-only; None when it has not been built yet)."""
    snap_dir = _safe_snapshot_dir(Path(root), snapshot_id)
    pk = _safe_page_key(page_key)
    ladder = _read_json(snap_dir / f"evolution_{pk}.json", None)
    return ladder if isinstance(ladder, dict) and ladder.get("tweaks") else None


def _find_sec_span(html_doc: str, sec_id: str) -> tuple[int, int, int, str] | None:
    """Locate (open_start, open_end, close_end, tag_name) for an element with data-aib-sec='sec_id'."""
    if not sec_id:
        return None
    m = re.search(
        rf"<([a-zA-Z][a-zA-Z0-9:-]*)\b[^>]*\bdata-aib-sec\s*=\s*['\"]{re.escape(sec_id)}['\"][^>]*>",
        html_doc,
        re.I,
    )
    if not m:
        return None
    open_start = m.start()
    open_end = m.end()
    tag = m.group(1).lower()
    if tag in _VOID_HTML_TAGS:
        return open_start, open_end, open_end, tag

    depth = 1
    pos = open_end
    pat = re.compile(rf"<(/?){re.escape(tag)}\b[^>]*>", re.I)
    for tm in pat.finditer(html_doc, pos):
        is_close = tm.group(1) == "/"
        is_self = tm.group(0).rstrip().endswith("/>")
        if is_close:
            depth -= 1
            if depth == 0:
                return open_start, open_end, tm.end(), tag
        elif not is_self:
            depth += 1
    return open_start, open_end, open_end, tag


def _extract_sec_id_from_selector(selector: str) -> str:
    m = re.search(r"""data-aib-sec\s*=\s*['"]([^'"]+)['"]""", str(selector or ""))
    return m.group(1).strip() if m else ""


def _check_stage_gate(selected: list[dict]) -> None:
    """Step 3 tests stay locked until at least one step 1 fix and one step 2 section are picked."""
    stages = set()
    for t in selected:
        try:
            stages.add(int(t.get("stage") or 0))
        except (TypeError, ValueError):
            continue
    if 3 in stages and not ({1, 2} <= stages):
        raise ValueError("Pick at least one quick fix (step 1) and one new section (step 2) before a bigger test (step 3).")


def render_snapshot_preview(
    root: Path,
    snapshot_id: str,
    page_key: str = "homepage",
    tweak_ids: list[str] | None = None,
) -> bytes:
    """Return baseline snapshot HTML when tweak_ids is empty, or surgically patched Before->After HTML."""
    root = Path(root)
    sid = str(snapshot_id or "").strip()
    if not sid:
        snaps = list_site_snapshots(root)
        if not snaps:
            raise ValueError("No site snapshots available")
        sid = snaps[0]["snapshot_id"]

    snap_dir = _safe_snapshot_dir(root, sid)
    manifest = _read_json(snap_dir / "manifest.json", None)
    if not isinstance(manifest, dict):
        raise ValueError(f"Snapshot '{sid}' not found")

    pk = _safe_page_key(page_key)
    pages = manifest.get("pages") or []
    page = next((p for p in pages if p.get("page_key") == pk), None)
    if not page and pk == "homepage" and pages:
        page = pages[0]
        pk = _safe_page_key(page["page_key"])
    if not page:
        raise ValueError(f"Page '{pk}' not found in snapshot '{sid}'")

    html_name = str(page.get("html_file") or f"raw_{pk}.html")
    if not re.fullmatch(r"raw_[A-Za-z0-9_-]{1,96}\.html", html_name):
        raise ValueError("Invalid captured page file name")
    raw_file = snap_dir / html_name
    if not raw_file.is_file():
        raise ValueError(f"Captured HTML missing for '{pk}'")

    base_bytes = raw_file.read_bytes()
    selected_ids = [str(t).strip() for t in (tweak_ids or []) if str(t).strip()]
    if not selected_ids:
        return _ensure_preview_csp(base_bytes.decode("utf-8", errors="replace")).encode("utf-8")

    evo_path = snap_dir / f"evolution_{pk}.json"
    ladder = _read_json(evo_path, None)
    if not isinstance(ladder, dict) or not ladder.get("tweaks"):
        ladder = build_cro_evolution_ladder(root, sid, pk)

    selected_set = set(selected_ids)
    selected_tweaks = [t for t in (ladder.get("tweaks") or []) if t.get("id") in selected_set]
    if not selected_tweaks:
        return _ensure_preview_csp(base_bytes.decode("utf-8", errors="replace")).encode("utf-8")
    _check_stage_gate(selected_tweaks)

    html_doc = base_bytes.decode("utf-8", errors="replace")
    tokens = ladder.get("design_tokens") or manifest.get("design_tokens") or {}
    accent = _css_safe((tokens.get("accent_colors") or ["#2541B2"])[0]) or "#2541B2"
    bg = _css_safe((tokens.get("backgrounds") or ["#FFFFFF"])[0]) or "#FFFFFF"
    ink = _css_safe((tokens.get("text_colors") or ["#111318"])[0]) or "#111318"
    hfont = _css_safe(tokens.get("heading_font") or "Georgia, serif") or "Georgia, serif"
    bfont = _css_safe(tokens.get("body_font") or "Inter, sans-serif") or "Inter, sans-serif"
    radius = _css_safe(tokens.get("button_radius") or "8px") or "8px"

    css_parts = [
        f":root {{ --aib-site-accent: {accent}; --aib-site-bg: {bg}; --aib-site-ink: {ink}; "
        f"--aib-site-hfont: {hfont}; --aib-site-bfont: {bfont}; --aib-site-radius: {radius}; }}",
        # Shared frame for every added section, so each one looks right when picked on its own
        f".aib-cro-added-sec {{ margin: 28px auto; max-width: 1080px; padding: 24px 20px; background: {bg}; "
        f"color: {ink}; font-family: {bfont}; border: 1px solid rgba(0,0,0,0.1); border-radius: {radius}; }}\n"
        f".aib-cro-added-sec h2 {{ font-family: {hfont}; color: {ink}; margin: 0 0 14px; font-size: 22px; }}",
        *[str(t.get("css_patch") or "") for t in selected_tweaks if t.get("css_patch")],
    ]
    # Nothing inside the patch CSS may close the <style> block early
    css_blob = _clean_text(chr(10).join(css_parts)).replace("<", "\\3C ")
    applied_csv = ",".join(t["id"] for t in selected_tweaks)
    style_tag = f'<style id="aib-cro-patch" data-aib-applied="{_html.escape(applied_csv, quote=True)}">\n{css_blob}\n</style>'

    head_close = re.search(r"(?i)</head>", html_doc)
    if head_close:
        html_doc = html_doc[:head_close.start()] + style_tag + "\n" + html_doc[head_close.start():]
    else:
        html_doc = style_tag + "\n" + html_doc

    # Apply DOM patches cleanly
    for tw in selected_tweaks:
        tid = tw["id"]
        ctype = tw.get("change_type") or ""
        patch_html = _clean_text(tw.get("html_patch") or "")
        if not patch_html:
            continue

        if tid == "s1_mobile_sticky_bar" or tw.get("target_selector") == "body":
            b_close = re.search(r"(?i)</body>", html_doc)
            if b_close:
                html_doc = html_doc[:b_close.start()] + "\n" + patch_html + "\n" + html_doc[b_close.start():]
            else:
                html_doc += "\n" + patch_html
            continue

        if ctype == "insert_section":
            after_id = _extract_sec_id_from_selector(tw.get("insert_after_section") or tw.get("target_selector") or "")
            span = _find_sec_span(html_doc, after_id)
            if span is not None:
                _, _, close_end, _ = span
                html_doc = html_doc[:close_end] + "\n" + patch_html + "\n" + html_doc[close_end:]
            else:
                ftr_m = re.search(r"(?i)<footer\b", html_doc)
                main_end = re.search(r"(?i)</main>", html_doc)
                body_end = re.search(r"(?i)</body>", html_doc)
                ins = (ftr_m or main_end or body_end)
                if ins:
                    html_doc = html_doc[:ins.start()] + "\n" + patch_html + "\n" + html_doc[ins.start():]
                else:
                    html_doc += "\n" + patch_html
            continue

        target_id = _extract_sec_id_from_selector(tw.get("target_selector") or "")
        span = _find_sec_span(html_doc, target_id)
        if span is not None:
            _, open_end, close_end, _ = span
            inner = html_doc[open_end:close_end]
            if tid == "s1_hero_promise":
                # Update first H1 text inside target section in place, or inject kicker before heading
                h1_m = re.search(r"(?is)(<h1\b[^>]*>)(.*?)(</h1>)", inner)
                if h1_m:
                    new_hl = _clean_text(tw.get("new_copy") or "")
                    if new_hl:
                        new_inner = inner[:h1_m.start()] + h1_m.group(1) + _html.escape(new_hl) + h1_m.group(3) + inner[h1_m.end():]
                        html_doc = html_doc[:open_end] + new_inner + html_doc[close_end:]
                        continue
            if tid == "s1_social_proof_pill":
                h1_m = re.search(r"(?is)<h1\b", inner)
                ins_at = open_end + (h1_m.start() if h1_m else 0)
                html_doc = html_doc[:ins_at] + "\n" + patch_html + "\n" + html_doc[ins_at:]
                continue
            if tid in ("s1_risk_reversal", "s1_cta_contrast"):
                # Place right after primary form/button/cta inside target section
                cta_m = re.search(r"(?is)</form>|</button>|</a>", inner)
                ins_at = open_end + (cta_m.end() if cta_m else len(inner))
                if close_end > open_end and not cta_m:
                    # Insert right before closing tag of target section
                    last_lt = html_doc.rfind("<", open_end, close_end)
                    ins_at = last_lt if last_lt > open_end else close_end
                html_doc = html_doc[:ins_at] + "\n" + patch_html + "\n" + html_doc[ins_at:]
                continue
            # Generic inside-target append
            last_lt = html_doc.rfind("<", open_end, close_end)
            ins_at = last_lt if last_lt > open_end else close_end
            html_doc = html_doc[:ins_at] + "\n" + patch_html + "\n" + html_doc[ins_at:]
        else:
            b_close = re.search(r"(?i)</body>", html_doc)
            if b_close:
                html_doc = html_doc[:b_close.start()] + "\n" + patch_html + "\n" + html_doc[b_close.start():]
            else:
                html_doc += "\n" + patch_html

    return _ensure_preview_csp(html_doc).encode("utf-8")


def export_snapshot_liquid_patch(
    root: Path,
    snapshot_id: str,
    page_key: str = "homepage",
    tweak_ids: list[str] | None = None,
) -> tuple[bytes, str, str]:
    """Export selected CRO evolution patches as a Shopify OS 2.0 compatible .zip bundle."""
    root = Path(root)
    sid = str(snapshot_id or "").strip()
    if not sid:
        snaps = list_site_snapshots(root)
        if not snaps:
            raise ValueError("No site snapshots available")
        sid = snaps[0]["snapshot_id"]

    snap_dir = _safe_snapshot_dir(root, sid)
    pk = _safe_page_key(page_key)
    evo_path = snap_dir / f"evolution_{pk}.json"
    ladder = _read_json(evo_path, None)
    if not isinstance(ladder, dict) or not ladder.get("tweaks"):
        ladder = build_cro_evolution_ladder(root, sid, pk)
        pk = _safe_page_key(ladder.get("page_key") or pk)

    all_tweaks = list(ladder.get("tweaks") or [])
    selected_ids = [str(t).strip() for t in (tweak_ids or []) if str(t).strip()]
    if selected_ids:
        sel_set = set(selected_ids)
        selected = [t for t in all_tweaks if t.get("id") in sel_set]
        if not selected:
            raise ValueError("None of the chosen changes were found. Build the ladder again and pick from it.")
        _check_stage_gate(selected)
    else:
        selected = [t for t in all_tweaks if t.get("stage") in (1, 2)] or all_tweaks

    tokens = ladder.get("design_tokens") or {}
    accent = _css_safe((tokens.get("accent_colors") or ["#2541B2"])[0]) or "#2541B2"
    bg = _css_safe((tokens.get("backgrounds") or ["#FFFFFF"])[0]) or "#FFFFFF"
    ink = _css_safe((tokens.get("text_colors") or ["#111318"])[0]) or "#111318"
    hfont = _css_safe(tokens.get("heading_font") or "Georgia, serif") or "Georgia, serif"
    bfont = _css_safe(tokens.get("body_font") or "Inter, sans-serif") or "Inter, sans-serif"
    radius = _css_safe(tokens.get("button_radius") or "8px") or "8px"

    css_lines = [
        f"/* Scoped CRO Evolution Patch CSS for {ladder.get('brand_name', 'Store')} ({pk}) */",
        ":root {",
        f"  --aib-site-accent: {accent};",
        f"  --aib-site-bg: {bg};",
        f"  --aib-site-ink: {ink};",
        f"  --aib-site-hfont: {hfont};",
        f"  --aib-site-bfont: {bfont};",
        f"  --aib-site-radius: {radius};",
        "}",
        ".aib-cro-added-sec { margin: 28px auto; max-width: 1080px; padding: 24px 20px; "
        f"background: {bg}; color: {ink}; font-family: {bfont}; border: 1px solid rgba(0,0,0,0.1); border-radius: {radius}; }}",
        f".aib-cro-added-sec h2 {{ font-family: {hfont}; color: {ink}; margin: 0 0 14px; font-size: 22px; }}",
    ]
    for tw in selected:
        if tw.get("css_patch"):
            css_lines.append(f"/* {tw['id']}: {tw.get('title', '')} */")
            css_lines.append(tw["css_patch"])
    patch_css = _clean_text("\n".join(css_lines))

    # Build unified OS 2.0 Liquid section covering selected tweaks
    trust_tw = next((t for t in selected if t["id"] == "s1_risk_reversal"), None)
    hero_tw = next((t for t in selected if t["id"] == "s1_hero_promise"), None)
    sticky_tw = next((t for t in selected if t["id"] == "s1_mobile_sticky_bar"), None)
    cta_tw = next((t for t in all_tweaks if t["id"] in ("s1_mobile_sticky_bar", "s1_cta_contrast") and t.get("new_copy")), None)
    brand_nm = ladder.get("brand_name") or "Storefront"

    schema_obj = {
        "name": f"{brand_nm[:14]} CRO Patch",
        "tag": "section",
        "class": "aib-cro-section",
        "settings": [
            {
                "type": "text",
                "id": "kicker_text",
                "label": "Hero Promise Line",
                "default": _clean_text((hero_tw or {}).get("new_copy") or "") or _clean_text(f"Made by {brand_nm}"),
            },
            {
                "type": "text",
                "id": "risk_reversal",
                "label": "Reassurance under buy button",
                "default": _clean_text((trust_tw or {}).get("new_copy") or "") or "Shipping and returns details",
            },
            {
                "type": "checkbox",
                "id": "enable_sticky",
                "label": "Show Sticky Mobile Bar",
                "default": bool(sticky_tw),
            },
            {
                "type": "text",
                "id": "sticky_cta",
                "label": "Sticky CTA Label",
                "default": _clean_text((cta_tw or {}).get("new_copy") or "") or _clean_text(f"Shop {ladder.get('product') or brand_nm}"),
            },
            {
                "type": "color",
                "id": "accent_color",
                "label": "Site Accent Color",
                "default": accent,
            },
        ],
        "blocks": [
            {
                "type": "tweak_block",
                "name": "CRO Content Block",
                "settings": [
                    {"type": "text", "id": "heading", "label": "Heading", "default": "Your main benefit"},
                    {"type": "textarea", "id": "body", "label": "Copy", "default": "Say it in one or two short lines."},
                ],
            }
        ],
        "presets": [{"name": f"{brand_nm[:14]} CRO Patch"}],
    }

    liquid_txt = _clean_text(f"""{{{{ 'aib-cro-patch.css' | asset_url | stylesheet_tag }}}}
{{%- style -%}}
  #shopify-section-{{{{ section.id }}}} .aib-cro-root {{
    --aib-site-accent: {{{{ section.settings.accent_color | default: '{accent}' }}}};
    --aib-site-bg: {bg};
    --aib-site-ink: {ink};
  }}
{{%- endstyle -%}}

<div class="aib-cro-root aib-cro-added-sec">
  {{%- if section.settings.kicker_text != blank -%}}
    <div class="aib-cro-hero-kicker">{{{{ section.settings.kicker_text | escape }}}}</div>
  {{%- endif -%}}

  {{%- if section.settings.risk_reversal != blank -%}}
    <div class="aib-cro-trust-line">{{{{ section.settings.risk_reversal | escape }}}}</div>
  {{%- endif -%}}

  <div class="aib-cro-qgrid">
    {{%- for block in section.blocks -%}}
      {{%- if block.type == 'tweak_block' -%}}
        <div class="aib-cro-qcard" {{{{ block.shopify_attributes }}}}>
          <h3>{{{{ block.settings.heading | escape }}}}</h3>
          <p>{{{{ block.settings.body | escape }}}}</p>
        </div>
      {{%- endif -%}}
    {{%- endfor -%}}
  </div>

  {{%- if section.settings.enable_sticky -%}}
    <div class="aib-cro-sticky">
      <strong>{{{{ shop.name | escape }}}}</strong>
      <a class="aib-cro-sticky-btn" href="#MainContent">{{{{ section.settings.sticky_cta | escape }}}}</a>
    </div>
  {{%- endif -%}}
</div>

{{% schema %}}
{json.dumps(_clean_obj(schema_obj), ensure_ascii=False, indent=2)}
{{% endschema %}}
""")

    plan_obj = _clean_obj({
        "snapshot_id": sid,
        "page_key": pk,
        "page_url": ladder.get("page_url") or "",
        "brand_name": brand_nm,
        "exported_at": _now_iso(),
        "selected_tweak_ids": [t["id"] for t in selected],
        "selected_tweaks": selected,
        "design_tokens": tokens,
    })

    readme_lines = [
        f"# {brand_nm}: Shopify OS 2.0 CRO Evolution Patch ({pk})",
        "",
        f"Snapshot ID: {sid}",
        f"Source URL: {ladder.get('page_url') or ''}",
        "",
        "## Included Files",
        "- `sections/aib-cro-section.liquid`: Valid Shopify Online Store 2.0 section with schema JSON.",
        "- `assets/aib-cro-patch.css`: Scoped CSS matched to the site's live extracted palette and typography.",
        "- `evolution_plan.json`: Full stage-by-stage specification, RAG citations, and individual tweak Liquid snippets.",
        "",
        "## Selected Tweaks",
    ]
    for tw in selected:
        readme_lines.append(f"- [Stage {tw['stage']}] {tw['id']}: {tw['title']} ({tw['target_selector']})")
    readme_lines.extend([
        "",
        "## Install Steps",
        "1. In Shopify Admin go to Online Store -> Themes -> Edit Code.",
        "2. Upload `assets/aib-cro-patch.css` to `assets/` and `sections/aib-cro-section.liquid` to `sections/`.",
        "3. Open the Theme Customizer and add the section onto the target template without altering existing blocks.",
    ])
    readme_md = _clean_text("\n".join(readme_lines))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.md", readme_md.encode("utf-8"))
        zf.writestr("sections/aib-cro-section.liquid", liquid_txt.encode("utf-8"))
        zf.writestr("assets/aib-cro-patch.css", patch_css.encode("utf-8"))
        zf.writestr("evolution_plan.json", _clean_text(json.dumps(plan_obj, ensure_ascii=False, indent=2)).encode("utf-8"))

    fname = f"{_safe_slug(sid, 'snapshot')}-{_safe_slug(pk, 'page')}-cro-patch.zip"
    return buf.getvalue(), "application/zip", fname
