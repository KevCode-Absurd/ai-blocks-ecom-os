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
"""

from __future__ import annotations

import base64
import csv
import difflib
import html as _html
import inspect
import io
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
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

from core import env_util
from core.engine import brand_brain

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
            except Exception:  # noqa: BLE001
                raw_err = str(exc).encode("utf-8")
            hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            return int(exc.code or 500), raw_err, (hdrs.get("content-type") or "text/plain").lower(), hdrs
        except Exception as exc:  # noqa: BLE001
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
    except Exception as exc:  # noqa: BLE001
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


def _brand_truth(root: Path) -> dict:
    """Compile active Brand Brain context, palette, typography, catalog, assets, and guardrails."""
    root = Path(root)
    ctx = brand_brain.compile_context(root, "landing")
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

    brand_name = _clean_text(gl.get("brand_name") or ctx.get("brand_name") or Path(root).name)
    raw_store_url = _clean_text(gl.get("store_url") or "")
    if not raw_store_url and ident.get("store_domain"):
        dom = str(ident["store_domain"]).strip()
        raw_store_url = dom if dom.startswith("http") else f"https://{dom}"
    store_url = ""
    if raw_store_url and raw_store_url.lower() not in ("not set", "none"):
        try:
            store_url = _normalize_url(raw_store_url).rstrip("/")
        except ValueError:
            store_url = ""

    shopify_domain = str(ident.get("shopify_domain") or ident.get("store_domain") or "").strip()
    currency = str(ident.get("currency") or "").upper() or _detect_currency(prod.get("price_range") or "", "INR")
    market = str(ident.get("market") or "").lower()

    # Palette resolution
    colors = gl.get("colors") or ctx.get("colors") or []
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
        payment_badge = "COD & Prepaid Accepted | Fast Dispatch"
    elif cod_allowed is False:
        payment_badge = "Prepaid Orders Only | Verified Fast Dispatch"
    else:
        payment_badge = "Tracked Storefront Shipping | 30-Day Return Policy"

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
                    verified_quotes.append({"quote": cleaned_q.strip('" '), "author": av.get("name") or "Verified Buyer", "grounded": True})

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
        if cname and not brand_brain._is_placeholder(cname):  # noqa: SLF001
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
        "hero_product": _clean_text(prod.get("hero_product") or ctx.get("hero_product") or (catalog[0]["name"] if catalog else f"{brand_name} Core Product")),
        "entry_product": _clean_text(prod.get("entry_product") or ""),
        "price_range": _clean_text(prod.get("price_range") or ""),
        "catalog": catalog,
        "best_sellers": [_clean_text(x) for x in (prod.get("best_sellers") or [])],
        "offers": [_clean_text(x) for x in (prod.get("bundles_offers") or [])],
        "usps": [_clean_text(u) for u in (gl.get("usps") or ctx.get("usps") or []) if _clean_text(u)],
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
        "brain_hash": ctx["brain_hash"],
    }


def _call_ai_text(root: Path, prompt: str, ai_caller=None) -> str:
    """Optional AI enrichment helper with safe offline fallback."""
    if ai_caller is not None:
        try:
            res = ai_caller(prompt)
            if isinstance(res, dict):
                return _clean_text(res.get("text") or res.get("content") or res.get("copy") or "")
            if isinstance(res, str):
                return _clean_text(res)
        except Exception:  # noqa: BLE001
            return ""
        return ""

    env = env_util.load_env(root)
    oai = (env.get("OPENAI_API_KEY") or "").strip()
    if oai:
        st, raw, _, _ = _call_fetcher(
            None,
            "https://api.openai.com/v1/chat/completions",
            payload={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.4,
            },
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {oai}"},
            method="POST",
            timeout=20,
        )
        if 200 <= st < 300 and raw:
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                txt = (((parsed.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                return _clean_text(txt)
            except (ValueError, IndexError):
                pass
    return ""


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
    truth = _brand_truth(root)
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
    except Exception:  # noqa: BLE001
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
        except Exception as exc:  # noqa: BLE001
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
                except Exception as exc:  # noqa: BLE001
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
        from PIL import Image  # noqa: PLC0415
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
            "openai": bool(env.get("OPENAI_API_KEY")),
        },
        "updated_at": st.get("updated_at"),
    }


def _safe_copy_filter(text: str, truth: dict) -> str:
    """Enforce zero em dashes and scrub any banned claim strings."""
    s = _clean_text(text)
    for claim in truth.get("banned_claims") or []:
        if len(claim) >= 4:
            s = re.sub(rf"\b{re.escape(claim)}\b", "verified specification", s, flags=re.I)
    return _clean_text(s)


def _pick_product(truth: dict, product_name: str = "") -> dict:
    cat = truth.get("catalog") or []
    if product_name:
        pl = product_name.strip().lower()
        hit = next((p for p in cat if pl == p["name"].lower() or pl in p["name"].lower()), None)
        if hit:
            return hit
    if cat:
        return cat[0]
    return {
        "id": _safe_slug(truth["hero_product"], "hero-sku"),
        "name": truth["hero_product"],
        "price": truth["price_range"] or "See store",
        "price_num": _parse_price_number(truth["price_range"] or "") or 1490.0,
        "url": truth["store_url"] or "#offer-stack",
        "what_it_is": f"{truth['hero_product']} designed for everyday reliability.",
        "key_features": "; ".join(truth["usps"][:3]) or "Precision materials and everyday utility",
        "who_buys": truth["avatars"][0]["name"] if truth.get("avatars") else "Everyday buyers",
        "core_benefit": truth["usps"][0] if truth.get("usps") else "Consistent daily performance",
        "positioning_angle": truth["elevator_pitch"] or f"Focused design by {truth['brand_name']}",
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
    usps = truth["usps"] or [
        "Engineered for everyday durability and reliability",
        "Transparent specifications with verified material grade",
        "Backed by responsive direct storefront support",
    ]
    av = avatar or (truth["avatars"][0] if truth.get("avatars") else {
        "name": "Core Buyer",
        "pain_points": [f"unreliable {truth['category']} alternatives"],
        "emotional_driver": "Confidence without guesswork",
        "objections": [],
    })
    pain = _safe_copy_filter((av.get("pain_points") or [f"compromised {truth['category']} quality"])[0], truth)
    comp = truth["competitors"][0] if truth.get("competitors") else {
        "name": "Generic Alternatives",
        "positioning": "Standard mass-market options",
        "price_range": "Varies",
        "strengths": "Basic entry availability",
        "gap": usps[0],
    }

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
        review_badge = f"Verified Customer Reviews ({len(v_quotes)} grounded)"
    else:
        review_items = [
            {
                "quote": f"Post-purchase review quotes for {prod['name']} are awaiting verified import in Brand Brain.",
                "author": "Verification Pending",
                "initials": "VP",
                "grounded": False,
            }
        ]
        review_badge = "Customer Reviews Pending Verification"

    # FAQs grounded in Brand Brain objections + catalog
    faq_items: list[dict] = []
    for obj in (av.get("objections") or [])[:3]:
        if obj.get("objection") and obj.get("rebuttal"):
            faq_items.append({
                "q": _safe_copy_filter(obj["objection"], truth),
                "a": _safe_copy_filter(obj["rebuttal"], truth),
            })
    faq_items.extend([
        {
            "q": f"What is included with {prod['name']}?",
            "a": _safe_copy_filter(f"{prod['name']} includes {prod.get('key_features') or usps[0]} at {prod.get('price') or 'official catalog pricing'}.", truth),
        },
        {
            "q": "What are shipping and payment terms?",
            "a": _safe_copy_filter(f"{truth['payment_badge']}. Orders ship directly from {brand}.", truth),
        },
        {
            "q": f"Who is {prod['name']} designed for?",
            "a": _safe_copy_filter(f"Built for {prod.get('who_buys') or av.get('name', 'daily users')} seeking {prod.get('core_benefit') or usps[0]}.", truth),
        },
    ])
    faq_items = faq_items[:6]

    # Bundles for offer stack
    cat = truth.get("catalog") or [prod]
    second_sku = cat[1] if len(cat) > 1 else prod
    p_num = prod.get("price_num") or 1490.0
    cur_lbl = "Rs " if truth["currency"] == "INR" else f"{truth['currency']} "
    offers_cfg = [
        {"name": f"Single {prod['name']}", "sub": "Standard storefront package", "price": prod.get("price") or f"{cur_lbl}{int(p_num)}", "tag": "Starter"},
        {"name": f"Duo Pack ({prod['name']} x2)", "sub": _safe_copy_filter(truth["offers"][0] if truth["offers"] else "Save on two-unit bundle", truth), "price": f"{cur_lbl}{int(round(p_num * 1.85))}", "tag": "Most Popular"},
        {"name": f"Complete Routine ({prod['name']} + {second_sku['name']})", "sub": "Full daily system", "price": f"{cur_lbl}{int(round((p_num + (second_sku.get('price_num') or p_num)) * 0.9))}", "tag": "Best Value"},
    ]

    # Common section library keyed by structural type
    sec_lib: dict[str, dict] = {
        "hero": {
            "id": "hero",
            "type": "hero",
            "title": "Above-the-Fold Hero",
            "enabled": True,
            "badge": review_badge,
            "heading": _safe_copy_filter(f"{prod['name']}: {prod.get('core_benefit') or usps[0]}", truth),
            "subheading": _safe_copy_filter(prod.get("what_it_is") or truth["elevator_pitch"] or f"Designed by {brand} for {av.get('name', 'everyday buyers')}.", truth),
            "bullets": [_safe_copy_filter(u, truth) for u in usps[:3]],
            "price": prod.get("price") or "See store",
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
            "heading": f"Trusted Across {brand}",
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
            "heading": _safe_copy_filter(f"Why {av.get('name', 'Buyers')} Switch to {prod['name']}", truth),
            "subheading": _safe_copy_filter(f"Built to solve {pain.lower()} without compromise.", truth),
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
                {"feature": "Primary Design Focus", "us": _safe_copy_filter(usps[0], truth), "them": _safe_copy_filter(comp.get("gap") or "Generic compromises", truth)},
                {"feature": "Materials & Specs", "us": _safe_copy_filter(prod.get("key_features") or usps[-1], truth), "them": "Standard baseline specs"},
                {"feature": "Buyer Protection", "us": truth["payment_badge"], "them": "Limited post-purchase support"},
            ],
        },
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
            "heading": _safe_copy_filter(f"Why I Finally Stopped Settling for {pain[:52]}", truth),
            "subheading": _safe_copy_filter(f"By {av.get('name', 'A Verified Buyer')} | {brand} Field Notes | 4 min read", truth),
            "cta_label": "Read the Full Story",
        })
        sections = [
            sec_lib["hero"],
            {
                "id": "problem_story",
                "type": "problem_story",
                "title": "First-Person Problem Narrative",
                "enabled": True,
                "heading": "It Started With the Same Daily Frustration",
                "body": _safe_copy_filter(
                    f"Every morning looked identical: dealing with {pain.lower()} while wondering why everyday options failed so quickly. "
                    f"Most brands promised durability, yet failed basic real-world use within weeks. Why did every alternative miss the root issue?",
                    truth,
                ),
            },
            {
                "id": "tried_everything",
                "type": "tried_everything",
                "title": "I Tried Everything (Failed Alternatives)",
                "enabled": True,
                "heading": "What I Tried Before Finding a Real Fix",
                "failed_items": [
                    f"Budget options from {comp['name']}",
                    "Overpriced novelty designs with weak construction",
                    "Bulky accessories that solved one annoyance and added two more",
                    "Trend-driven alternatives lacking real specs",
                ],
                "body": _safe_copy_filter(
                    f"None of those tackled {comp.get('gap') or usps[0]}. Within days, the same compromises returned.",
                    truth,
                ),
            },
            {
                "id": "discovery_callout",
                "type": "discovery_callout",
                "title": "Why I Switched (Discovery Box)",
                "enabled": True,
                "heading": f"What Changed When I Tested {prod['name']}",
                "body": _safe_copy_filter(
                    f"Switching to {brand}'s {prod['name']} stood out immediately because it was built around {usps[0].lower()}.",
                    truth,
                ),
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
                    _safe_copy_filter("You prefer direct D2C value with clear policies", truth),
                ],
                "not_for_items": [
                    "You are looking for the cheapest disposable alternative",
                    "You do not value long-term material specifications",
                ],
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
                "heading": _safe_copy_filter(f"Solves {pain[:48]} Without Guesswork", truth),
                "body": _safe_copy_filter(f"{prod['name']} directly addresses {pain.lower()} using {usps[0].lower()}.", truth),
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
                "heading": _safe_copy_filter((usps[1] if len(usps) > 1 else prod.get("key_features") or "Verified Build & Materials")[:68], truth),
                "body": _safe_copy_filter(f"Unlike {comp['name']}, {brand} builds with {prod.get('key_features') or usps[0]}.", truth),
                "cta_label": "Compare Specs",
                "image": gallery_imgs[2] if len(gallery_imgs) > 2 else hero_img,
            },
            {
                "number": "04",
                "heading": _safe_copy_filter(f"Built for {av.get('name', 'Daily Buyers')} Every Day", truth),
                "body": _safe_copy_filter(f"Designed specifically for {prod.get('who_buys') or av.get('name', 'real routines')} so nothing feels awkward.", truth),
                "cta_label": "Claim Offer",
                "image": gallery_imgs[3] if len(gallery_imgs) > 3 else hero_img,
            },
            {
                "number": "05",
                "heading": _safe_copy_filter(f"Clear Terms: {truth['payment_badge']}", truth),
                "body": _safe_copy_filter(f"Order confidently with transparent pricing ({prod.get('price') or 'catalog price'}) and {truth['payment_badge'].lower()}.", truth),
                "cta_label": f"Order {prod['name']}",
                "image": gallery_imgs[4] if len(gallery_imgs) > 4 else hero_img,
            },
        ]
        var = "A" if str(design_variant or "B").upper() == "A" else "B"
        sec_lib["hero"].update({
            "heading": _safe_copy_filter(f"5 Reasons {av.get('name', 'Shoppers')} Are Switching to {prod['name']}", truth),
            "subheading": _safe_copy_filter(goal or f"Why {brand} outperforms generic {truth['category']} alternatives (Design {var}).", truth),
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
            "badge": _safe_copy_filter(truth["offers"][0] if truth["offers"] else f"Featured {brand} Offer", truth),
            "heading": _safe_copy_filter(f"Save on {prod['name']} Bundles Today", truth),
            "subheading": _safe_copy_filter(goal or f"Lock in {brand} catalog pricing with {truth['payment_badge'].lower()}.", truth),
            "cta_label": "Claim Bundle Offer",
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

    return _clean_obj(sections), _clean_obj(quiz_config)


def _build_quiz_config(truth: dict, primary_prod: dict, avatar: dict) -> dict:
    """Build deterministic multi-criteria weighted SKU quiz config against Brand Brain catalog."""
    catalog = truth.get("catalog") or [primary_prod]
    sku_entries: list[dict] = []
    for idx, p in enumerate(catalog[:8]):
        p_num = p.get("price_num") or 1490.0
        text_blob = f"{p.get('name', '')} {p.get('what_it_is', '')} {p.get('key_features', '')} {p.get('who_buys', '')} {p.get('core_benefit', '')}".lower()
        tags = []
        if any(w in text_blob for w in ("commute", "travel", "portable", "tumbler", "daily", "work")):
            tags.append("on_the_go")
        if any(w in text_blob for w in ("home", "counter", "french press", "ceramic", "slow", "table")):
            tags.append("home_ritual")
        if idx == 0 or p["name"].lower() == truth["hero_product"].lower():
            tags.append("hero")
        if p_num <= 1600:
            tags.append("mid_budget")
        if p_num > 1800:
            tags.append("premium_tier")
        sku_entries.append({
            "id": p.get("id") or _safe_slug(p["name"], f"sku-{idx + 1}"),
            "name": _safe_copy_filter(p["name"], truth),
            "price": _safe_copy_filter(p.get("price") or "See store", truth),
            "price_num": p_num,
            "url": p.get("url") or truth["store_url"] or "#offer-stack",
            "benefit": _safe_copy_filter(p.get("core_benefit") or p.get("what_it_is") or "Everyday performance", truth),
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
            "subtitle": "Prioritizes verified product features.",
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
                    "label": f"Proven best-seller ({truth['hero_product']})",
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
            '<p class="qz-sub">' + esc(res.reason) + ' Instead of guessing, explore our verified best seller below or adjust a step.</p>' +
            (fb ? '<div class="qz-fb"><strong>Best Seller: ' + esc(fb.name) + ' (' + esc(fb.price) + ')</strong>' +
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
    pal = truth["palette"]
    typo = truth["typography"]
    brand = truth["brand_name"]
    sections = [s for s in (page.get("sections") or []) if s.get("enabled", True)]

    def _img_url(raw_u: str) -> str:
        u = str(raw_u or "").strip()
        if not u:
            return ""
        if inline_local_assets and root is not None and u.startswith("/api/desk/brandbrain/asset?path="):
            rel = urllib.parse.unquote(u.split("path=", 1)[1])
            fp = (Path(root) / "brand_brain" / "assets" / rel).resolve()
            if fp.is_file() and fp.stat().st_size <= 2_000_000:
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
            blocks_html.append(f"""
<section class="lp-sec lp-hero" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-hero-grid">
    <div class="lp-hero-copy">
      <span class="lp-pill"><span class="lp-stars">&#9733;&#9733;&#9733;&#9733;&#9733;</span> {_html.escape(sec.get('badge') or brand)}</span>
      <h1>{_html.escape(sec.get('heading') or '')}</h1>
      <p class="lp-sub">{_html.escape(sec.get('subheading') or '')}</p>
      {bullets_html}
      {price_line}
      <div class="lp-cta-row">
        <a class="lp-btn" href="{_html.escape(sec.get('cta_url') or '#offer-stack')}">{_html.escape(sec.get('cta_label') or 'Shop Now')}</a>
      </div>
      <div class="lp-risk">{_html.escape(sec.get('risk_reversal') or truth['payment_badge'])}</div>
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
<section class="lp-sec" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-narrow">
    <h2>{_html.escape(sec.get('heading') or '')}</h2>
    <p class="lp-prose">{_html.escape(sec.get('body') or '')}</p>
  </div>
</section>""")
        elif stype == "tried_everything":
            failed_li = "".join(f'<li>{_html.escape(x)}</li>' for x in (sec.get("failed_items") or []))
            blocks_html.append(f"""
<section class="lp-sec lp-tint" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-split">
    <div class="lp-card-box"><h3>What Fell Short</h3><ul class="lp-xlist">{failed_li}</ul></div>
    <div><h2>{_html.escape(sec.get('heading') or '')}</h2><p class="lp-prose">{_html.escape(sec.get('body') or '')}</p></div>
  </div>
</section>""")
        elif stype == "discovery_callout":
            chk_li = "".join(f'<li>{_html.escape(x)}</li>' for x in (sec.get("checks") or []))
            blocks_html.append(f"""
<section class="lp-sec" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-love-box">
    <div class="lp-split">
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
<section class="lp-sec" id="sec-{_html.escape(sec['id'])}">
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
<section class="lp-sec" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <p class="lp-sub lp-center">{_html.escape(sec.get('subheading') or '')}</p>
    <div class="lp-bento-grid">{cards}</div>
  </div>
</section>""")
        elif stype == "comparison_table":
            rows_html = "".join(
                f'<tr><td>{_html.escape(r.get("feature", ""))}</td><td class="lp-us">{_html.escape(r.get("us", ""))}</td><td class="lp-them">{_html.escape(r.get("them", ""))}</td></tr>'
                for r in (sec.get("rows") or [])
            )
            blocks_html.append(f"""
<section class="lp-sec lp-tint" id="sec-{_html.escape(sec['id'])}">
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
<section class="lp-sec" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap lp-split">
    <div class="lp-card-box"><h3>Built For You If</h3><ul class="lp-bullets">{f_li}</ul></div>
    <div class="lp-card-box"><h3>Not For You If</h3><ul class="lp-xlist">{nf_li}</ul></div>
  </div>
</section>""")
        elif stype == "reviews":
            rcards = "".join(
                f'<article class="lp-rev-card"><div class="lp-stars">&#9733;&#9733;&#9733;&#9733;&#9733;</div>'
                f'<p>"{_html.escape(it.get("quote", ""))}"</p>'
                f'<div class="lp-rev-meta"><span class="lp-av">{_html.escape(it.get("initials", "VB"))}</span>'
                f'<strong>{_html.escape(it.get("author", ""))}</strong></div></article>'
                for it in (sec.get("items") or [])
            )
            blocks_html.append(f"""
<section class="lp-sec" id="sec-{_html.escape(sec['id'])}">
  <div class="lp-wrap">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <div class="lp-rev-grid">{rcards}</div>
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
<section class="lp-sec lp-tint" id="sec-offer_stack">
  <div class="lp-wrap lp-narrow">
    <h2 class="lp-center">{_html.escape(sec.get('heading') or '')}</h2>
    <p class="lp-sub lp-center">{_html.escape(sec.get('subheading') or '')}</p>
    <div class="lp-bundle-opts">{opts_html}</div>
    <div class="lp-center" style="margin-top:16px">
      <a class="lp-btn" id="lp-offer-atc" href="{_html.escape(sec.get('cta_url') or '#')}">{_html.escape(sec.get('cta_label') or 'Add to Cart')}</a>
      <div class="lp-risk">{_html.escape(sec.get('risk_reversal') or truth['payment_badge'])}</div>
    </div>
  </div>
</section>""")
        elif stype == "quiz_engine":
            qcfg = sec.get("quiz_config") or page.get("quiz_config") or {}
            quiz_js = _quiz_engine_js_source(qcfg)
            blocks_html.append(f"""
<section class="lp-sec" id="sec-quiz_engine">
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
<section class="lp-sec" id="sec-{_html.escape(sec['id'])}">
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
.lp-btn{{display:inline-flex;align-items:center;justify-content:center;padding:13px 26px;border-radius:999px;background:var(--primary);color:#fff;font-weight:700;text-decoration:none;border:0;cursor:pointer}}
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
@media(max-width:780px){{.lp-hero-grid,.lp-split,.lp-bento-grid,.lp-rev-grid,.lp-reason{{grid-template-columns:1fr}}.lp-reason.lp-rev .lp-reason-media{{order:0}}}}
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


def _persist_page_and_html(root: Path, page: dict) -> dict:
    truth = _brand_truth(root)
    html_str = _render_sections_html(page, truth, inline_local_assets=False, root=root)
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


def clone_url_structure(
    root: Path,
    source_url: str,
    template_hint: str = "pdp",
    fetcher=None,
    use_ai: bool = False,
    ai_caller=None,
) -> dict:
    """Scrape public URL DOM hierarchy ONLY (never competitor copy/claims) and rebuild strictly on-brand."""
    root = Path(root)
    target_url = _normalize_url(source_url)
    st, raw, _, _ = _call_fetcher(fetcher, target_url, method="GET", timeout=15)
    if (st == 0 or st in (403, 429)) and fetcher is None:
        st2, raw2, _ = _firecrawl_scrape_html(root, target_url)
        if st2 == 200 and raw2:
            st, raw = st2, raw2
    if not (200 <= st < 300) or not raw:
        raise ValueError(f"Could not fetch URL structure from {target_url} (HTTP {st})")

    html_txt = raw.decode("utf-8", errors="replace")
    dom = _DomHierarchyParser()
    try:
        dom.feed(html_txt)
    except Exception:  # noqa: BLE001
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

    truth = _brand_truth(root)
    prod = _pick_product(truth)
    hint = template_hint if template_hint in TEMPLATE_TYPES else "pdp"
    sections, quiz_cfg = _build_default_sections(truth, hint, prod, None, cloned_order=detected)

    if use_ai:
        ai_h = _call_ai_text(
            root,
            f"Write a crisp 8-word headline for {truth['brand_name']} {prod['name']} solving {truth['avatars'][0]['pain_points'][0] if truth['avatars'] and truth['avatars'][0].get('pain_points') else truth['category']}. Zero em dashes.",
            ai_caller=ai_caller,
        )
        if ai_h and sections and sections[0].get("type") == "hero":
            sections[0]["heading"] = _safe_copy_filter(ai_h[:110], truth)

    title = _safe_copy_filter(f"{truth['brand_name']} {prod['name']} ({TEMPLATE_LABELS[hint]})", truth)
    page = _clean_obj({
        "id": _new_id("lp"),
        "title": title,
        "slug": _safe_slug(title, hint),
        "template_type": hint,
        "design_variant": "B",
        "source_mode": "cloned_url",
        "source_url": target_url,
        "detected_hierarchy": detected,
        "product": prod["name"],
        "status": "draft",
        "brain_hash": truth["brain_hash"],
        "sections": sections,
        "quiz_config": quiz_cfg,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    })
    saved = _persist_page_and_html(root, page)
    return {"ok": True, "page": saved}


def generate_funnel_page(
    root: Path,
    template_type: str,
    product: str = "",
    title: str = "",
    goal: str = "",
    target_avatar: str = "",
    use_ai: bool = False,
    design_variant: str = "B",
    ai_caller=None,
) -> dict:
    """Build any of the 5 specialized D2C funnel templates strictly grounded in Brand Brain."""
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

    sections, quiz_cfg = _build_default_sections(
        truth,
        ttype,
        prod,
        av,
        goal=_clean_text(goal),
        design_variant=design_variant,
    )

    if use_ai:
        ai_h = _call_ai_text(
            root,
            f"Refine this D2C {ttype} hero headline for {truth['brand_name']} ({prod['name']}). Voice: {truth['voice'].get('personality', 'direct')}. Zero em dashes.",
            ai_caller=ai_caller,
        )
        if ai_h and sections and sections[0].get("type") == "hero":
            sections[0]["heading"] = _safe_copy_filter(ai_h[:110], truth)

    final_title = _safe_copy_filter(title or f"{truth['brand_name']} {prod['name']} - {TEMPLATE_LABELS[ttype]}", truth)
    page = _clean_obj({
        "id": _new_id("lp"),
        "title": final_title,
        "slug": _safe_slug(final_title, ttype),
        "template_type": ttype,
        "design_variant": "A" if str(design_variant).upper() == "A" else "B",
        "source_mode": "template",
        "source_url": "",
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
    saved = _persist_page_and_html(root, page)
    return {"ok": True, "page": saved}


def update_page_section(root: Path, page_id: str, action: str, payload: dict | None = None, ai_caller=None) -> dict:
    """Reorder, toggle, edit, or revise landing page sections, stripping em dashes & validating markup."""
    root = Path(root)
    payload = dict(payload or {})
    st = _load_pages_state(root)
    page = next((p for p in (st.get("pages") or []) if p.get("id") == page_id), None)
    if not page:
        raise ValueError(f"Landing page '{page_id}' not found")

    truth = _brand_truth(root)
    sections = list(page.get("sections") or [])
    act = str(action or "edit").strip().lower()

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
    elif act in ("edit", "revise"):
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
            if act == "revise" and payload.get("instruction"):
                instr = _safe_copy_filter(payload["instruction"], truth)
                ai_txt = _call_ai_text(
                    root,
                    f"Revise section '{sec.get('title')}' for {truth['brand_name']}: {instr}. Current heading: {sec.get('heading')}. Zero em dashes.",
                    ai_caller=ai_caller,
                )
                if ai_txt:
                    sec["subheading"] = _safe_copy_filter(ai_txt[:220], truth)
                else:
                    sec["subheading"] = _safe_copy_filter(f"{sec.get('subheading', '')} ({instr})".strip(), truth)
    else:
        raise ValueError(f"Unsupported section action '{action}'")

    page["sections"] = _clean_obj(sections)
    page["updated_at"] = _now_iso()
    saved = _persist_page_and_html(root, page)
    return {"ok": True, "page": saved}


def render_page_html(root: Path, page_id: str) -> bytes:
    """Return self-contained desktop+mobile preview HTML bytes for a landing page."""
    root = Path(root)
    st = _load_pages_state(root)
    page = next((p for p in (st.get("pages") or []) if p.get("id") == page_id), None)
    if not page:
        raise ValueError(f"Landing page '{page_id}' not found")
    truth = _brand_truth(root)
    html_str = _render_sections_html(page, truth, inline_local_assets=False, root=root)
    return _clean_text(html_str).encode("utf-8")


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
        else f"<div class=\"ecomos-block\">{{{{ section.settings.heading | escape }}}}</div>"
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
        html_str = _render_sections_html(page, truth, inline_local_assets=True, root=root)
        return _clean_text(html_str).encode("utf-8"), "text/html", f"{slug}.html"
    if f in ("shopify", "shopify_zip", "zip"):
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
    truth = _brand_truth(root)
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
        html_text = render_page_html(root, page_id).decode("utf-8", errors="replace")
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
