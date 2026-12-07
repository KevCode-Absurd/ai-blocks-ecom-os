"""Shared Growth Desk primitives: one canonical owner for text cleaning, atomic JSON, safe HTTP,
palette/currency helpers, Brand Brain truth compilation, and template loading (ADR-001, ADR-002).
"""

from __future__ import annotations

import functools
import html as _html
import inspect
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from core import env_util
from core.common import strip_em_dashes, write_json_atomic
from core.http_client import validate_public_url

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"

_OWNER_NOTE_RE = re.compile(r"\s*\[(?:owner|source|verify|cited)\s*:[^\]]*\]", re.I)


@functools.lru_cache(maxsize=64)
def load_template(*parts: str) -> str:
    """Load a static template file under `core/templates/` with in-process caching."""
    return (TEMPLATES_DIR.joinpath(*parts)).read_text(encoding="utf-8")


@functools.lru_cache(maxsize=32)
def load_template_json(*parts: str) -> Any:
    """Load and parse a static JSON catalog/preset file under `core/templates/`."""
    return json.loads(load_template(*parts))


def clean_text(val: object, *, strip_notes: bool = False) -> str:
    """Strip em dashes and normalize whitespace; optionally strip `[owner: ...]` tags and markdown bold."""
    s = strip_em_dashes(str(val or ""))
    if strip_notes:
        s = _OWNER_NOTE_RE.sub("", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        return re.sub(r"[ \t]{2,}", " ", s).strip()
    return s.strip()


def clean_obj(obj: Any, *, strip_notes: bool = False) -> Any:
    """Recursively strip em dashes (and optional notes) across nested dict/list structures."""
    if isinstance(obj, str):
        return clean_text(obj, strip_notes=strip_notes) if strip_notes else strip_em_dashes(obj)
    if isinstance(obj, list):
        return [clean_obj(x, strip_notes=strip_notes) for x in obj]
    if isinstance(obj, dict):
        return {k: clean_obj(v, strip_notes=strip_notes) for k, v in obj.items()}
    return obj


def desk_dir(root: str | Path, subdir: str) -> Path:
    p = Path(root) / "outputs" / subdir
    p.mkdir(parents=True, exist_ok=True)
    return p


def read_json(path: Path, default: Any) -> Any:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return default


def write_json(path: Path, data: Any, *, strip_notes: bool = False) -> None:
    cleaned = clean_obj(data, strip_notes=strip_notes)
    write_json_atomic(path, cleaned)


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(3)}"


def safe_slug(text: str, fallback: str = "item", *, max_len: int = 64, allow_upper: bool = False) -> str:
    if allow_upper:
        s = re.sub(r"[^A-Za-z0-9_-]+", "_", str(text or "")).strip("_")[:max_len]
    else:
        s = re.sub(r"[^a-z0-9-]+", "-", clean_text(text, strip_notes=True).lower()).strip("-")[:max_len]
    return s or fallback


def parse_price_number(raw: object) -> float | None:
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


def detect_currency(raw: object, default_cur: str = "INR") -> str:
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


def dark_hex(hex_color: str, factor: float = 0.82) -> str:
    hx = str(hex_color or "").strip().lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", hx):
        return "#1A2E7A"
    r = max(0, min(255, int(int(hx[0:2], 16) * factor)))
    g = max(0, min(255, int(int(hx[2:4], 16) * factor)))
    b = max(0, min(255, int(int(hx[4:6], 16) * factor)))
    return f"#{r:02X}{g:02X}{b:02X}"


def tint_hex(hex_color: str) -> str:
    hx = str(hex_color or "").strip().lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", hx):
        return "#F2F4FB"
    r = int(int(hx[0:2], 16) * 0.1 + 255 * 0.9)
    g = int(int(hx[2:4], 16) * 0.1 + 255 * 0.9)
    b = int(int(hx[4:6], 16) * 0.1 + 255 * 0.9)
    return f"#{r:02X}{g:02X}{b:02X}"


def normalize_host(netloc: str) -> str:
    host = str(netloc or "").strip().lower().split("@")[-1]
    if ":" in host and not host.startswith("["):
        h, port = host.rsplit(":", 1)
        if port in ("80", "443"):
            host = h
    return host[4:] if host.startswith("www.") else host


def validate_public_host(hostname: str) -> None:
    """Delegate host SSRF validation to canonical `core.http_client.validate_public_url`."""
    host = str(hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL host is empty")
    validate_public_url(f"https://{host}/", allow_http=True, resolve_dns=False)


class RedirectLimitHandler(urllib.request.HTTPRedirectHandler):
    """Enforce bounded redirects and re-validate every hop against SSRF rules."""

    def __init__(self, max_redirects: int = 5):
        super().__init__()
        self.max_redirects = max_redirects
        self.redirect_count = 0

    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        self.redirect_count += 1
        if self.redirect_count > self.max_redirects:
            raise urllib.error.HTTPError(req.full_url, code, "Too many redirects", headers, fp)
        target = urllib.parse.urljoin(req.full_url, newurl)
        try:
            validate_public_url(target, allow_http=True, resolve_dns=False)
        except ValueError as exc:
            raise urllib.error.URLError(str(exc)) from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def normalize_public_url(raw_url: str, *, allow_empty: bool = False) -> str:
    raw = str(raw_url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("URL is required")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = ("https:" + raw) if raw.startswith("//") else ("https://" + raw.lstrip("/"))
    validate_public_url(raw, allow_http=True, resolve_dns=False)
    p = urllib.parse.urlsplit(raw)
    path = re.sub(r"/{2,}", "/", p.path or "/")
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))


def call_fetcher(
    fetcher: Any,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    timeout: int = 15,
    max_bytes: int = 1_500_000,
    max_redirects: int = 5,
    user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
) -> tuple[int, bytes, str, dict[str, Any]]:
    """Unified SSRF-safe HTTP and test-callback fetcher for all Growth Desks."""
    req_headers: dict[str, str] = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml,application/json,text/plain;q=0.9,*/*;q=0.8",
        **(headers or {}),
    }
    if fetcher is None:
        validate_public_url(url, allow_http=True, resolve_dns=False)
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        if data is not None and "Content-Type" not in req_headers:
            req_headers["Content-Type"] = "application/json"
        eff_method = method if (payload is None and method) else ("POST" if data is not None else "GET")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=eff_method)
        opener = urllib.request.build_opener(RedirectLimitHandler(max_redirects=max_redirects))
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                hdrs: dict[str, Any] = {k.lower(): v for k, v in resp.headers.items()}
                hdrs["_final_url"] = resp.geturl() if hasattr(resp, "geturl") else url
                raw = resp.read(max_bytes + 1)[:max_bytes]
                return status, raw, ctype, hdrs
        except urllib.error.HTTPError as exc:
            try:
                raw_err = exc.read(max_bytes) if hasattr(exc, "read") else b""
            except Exception:
                raw_err = str(exc).encode("utf-8")
            hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            return int(exc.code or 500), raw_err, str(hdrs.get("content-type") or "text/plain").lower(), hdrs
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


def firecrawl_scrape_html(root: Path, url: str, fetcher: Any = None, *, include_markdown: bool = False) -> tuple[int, bytes, str]:
    env = env_util.load_env(root)
    fc_key = (env.get("FIRECRAWL_API_KEY") or "").strip()
    if not fc_key:
        return 0, b"", ""
    formats = ["rawHtml", "html", "markdown"] if include_markdown else ["rawHtml", "html"]
    st, raw, _, _ = call_fetcher(
        fetcher,
        "https://api.firecrawl.dev/v1/scrape",
        payload={"url": url, "formats": formats},
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {fc_key}"},
        method="POST",
        timeout=20,
    )
    if 200 <= st < 300 and raw:
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
            data = parsed.get("data") if isinstance(parsed, dict) else {}
            if isinstance(data, dict):
                html_str = data.get("rawHtml") or data.get("html") or ""
                if html_str:
                    return 200, str(html_str).encode("utf-8"), "text/html"
                md_str = data.get("markdown") or ""
                if include_markdown and md_str:
                    return 200, f"<html><body><main>{_html.escape(str(md_str))}</main></body></html>".encode("utf-8"), "text/html"
        except ValueError:
            pass
    return 0, b"", ""


def extract_banned_claims(gl: dict[str, Any], bb_json: dict[str, Any], *, strip_notes: bool = False) -> list[str]:
    banned: list[str] = []
    seen: set[str] = set()
    voice = gl.get("voice") if isinstance(gl.get("voice"), dict) else {}
    creative = bb_json.get("creative") if isinstance(bb_json.get("creative"), dict) else {}
    sources: list[Any] = [*(gl.get("guardrails") or []), *(voice.get("donts") or []), *(creative.get("banned_claims") or [])]
    for raw_b in sources:
        txt = clean_text(raw_b, strip_notes=strip_notes)
        if not txt or "em dash" in txt.lower():
            continue
        claim = re.sub(r"^(?:never\s+(?:say|claim|use)|avoid|don't\s+claim)\s*:?\s*", "", txt, flags=re.I).strip("* \"'")
        if claim and claim.lower() not in seen:
            seen.add(claim.lower())
            banned.append(claim)
    return banned


def extract_policy_cod(
    avatars: list[dict[str, Any]],
    diag: dict[str, Any],
    gl: dict[str, Any],
    prod: dict[str, Any],
    market: str,
    *,
    include_decisions: bool = False,
    strip_notes: bool = False,
) -> tuple[list[str], bool | None, str]:
    policy_texts: list[str] = []
    for av in avatars:
        for obj in av.get("objections") or []:
            reb = clean_text(obj.get("rebuttal"), strip_notes=strip_notes)
            if reb:
                policy_texts.append(reb)
    for note in diag.get("product_notes") or []:
        policy_texts.append(clean_text(note, strip_notes=strip_notes))
    for g in gl.get("guardrails") or []:
        policy_texts.append(clean_text(g, strip_notes=strip_notes))
    for off in prod.get("bundles_offers") or []:
        policy_texts.append(clean_text(off, strip_notes=strip_notes))
    if include_decisions:
        for dec in diag.get("key_decisions") or []:
            dtxt = clean_text(dec.get("decision") or "", strip_notes=strip_notes)
            if dtxt:
                policy_texts.append(dtxt)

    blob = " ".join(policy_texts).lower()
    cod_allowed: bool | None = None
    if "no cod" in blob or "prepaid only" in blob or "prepaid-only" in blob or market in ("india_prepaid", "global_prepaid"):
        cod_allowed = False
    elif "cod available" in blob or "cash on delivery" in blob or market == "india_cod_heavy":
        cod_allowed = True

    if cod_allowed is True:
        badge = "Cash on delivery and prepaid accepted"
    elif cod_allowed is False:
        badge = "Prepaid orders only"
    else:
        badge = "Secure checkout"
    return policy_texts, cod_allowed, badge


def resolve_palette(gl: dict[str, Any], theme_json: dict[str, Any]) -> dict[str, str]:
    colors = gl.get("colors") or []

    def _pick(pred: Any, theme_key: str, default: str) -> str:
        val = next((str(c.get("hex") or "") for c in colors if pred(c)), "")
        if not val and theme_key and theme_json.get(theme_key):
            val = str(theme_json[theme_key])
        return val.strip() if re.fullmatch(r"#[0-9a-fA-F]{3,8}", val.strip()) else default

    primary = _pick(lambda c: "accent" in (c.get("role") or "").lower() or "primary" in (c.get("role") or "").lower(), "", "")
    if not primary and colors:
        cand = str(colors[0].get("hex") or "").strip()
        if re.fullmatch(r"#[0-9a-fA-F]{3,8}", cand):
            primary = cand
    if not primary and theme_json.get("accent"):
        cand = str(theme_json["accent"]).strip()
        if re.fullmatch(r"#[0-9a-fA-F]{3,8}", cand):
            primary = cand
    primary = (primary or "#2541B2").upper()
    primary_deep = dark_hex(primary, 0.82)
    primary_tint = tint_hex(primary)

    bg_col = _pick(lambda c: "background" in (c.get("role") or "").lower() or "canvas" in (c.get("name") or "").lower(), "page", "#FFFFFF")
    ink_col = _pick(lambda c: "text" in (c.get("role") or "").lower() or "ink" in (c.get("name") or "").lower(), "ink", "#111318")
    sec_col = _pick(lambda c: "secondary" in (c.get("role") or "").lower(), "", "")
    if not sec_col and len(colors) >= 2:
        cand = str(colors[1].get("hex") or "").strip()
        if re.fullmatch(r"#[0-9a-fA-F]{3,8}", cand):
            sec_col = cand
    return {
        "primary": primary,
        "primary_deep": primary_deep,
        "primary_tint": primary_tint,
        "secondary": sec_col or primary_deep,
        "bg": bg_col,
        "ink": ink_col,
    }


def compile_brand_truth(root: Path, *, mode: Literal["landing", "seo"] = "landing") -> dict[str, Any]:
    """One canonical Brand Brain truth compiler shared by Landing Desk and SEO Desk."""
    from core.engine import brand_brain

    root = Path(root)
    strip_notes = mode == "landing"
    ctx = brand_brain.compile_context(root, "seo") if mode == "seo" else {}
    brain_hash = str(ctx.get("brain_hash") or brand_brain.compute_brain_hash(root))
    gl = brand_brain.parse_brand_guidelines(root)
    prod = brand_brain.parse_products(root)
    comp = brand_brain.parse_competitors(root)
    avatars = brand_brain.parse_avatars(root)
    diag = brand_brain.parse_diagnosis(root)
    bb_raw = read_json(root / "brand_brain.json", {})
    bb_json: dict[str, Any] = bb_raw if isinstance(bb_raw, dict) else {}
    ident: dict[str, Any] = bb_json.get("identity") if isinstance(bb_json.get("identity"), dict) else {}

    brand_name = clean_text(gl.get("brand_name") or ctx.get("brand_name") or root.name, strip_notes=strip_notes)
    raw_store = clean_text(gl.get("store_url") or "", strip_notes=strip_notes)
    if not raw_store and ident.get("store_domain"):
        dom = str(ident["store_domain"]).strip()
        raw_store = dom if dom.startswith("http") else f"https://{dom}"
    store_url = ""
    if raw_store and raw_store.lower() not in ("not set", "none"):
        try:
            u = normalize_public_url(raw_store)
            if mode == "seo":
                sp = urllib.parse.urlsplit(u)
                store_url = f"{sp.scheme}://{sp.netloc}".rstrip("/")
            else:
                store_url = u.rstrip("/")
        except ValueError:
            store_url = ""

    currency = str(ident.get("currency") or "").upper() or detect_currency(prod.get("price_range") or "", "INR")
    market = str(ident.get("market") or "").lower()
    policy_texts, cod_allowed, payment_badge = extract_policy_cod(
        avatars, diag, gl, prod, market, include_decisions=(mode == "seo"), strip_notes=strip_notes
    )
    banned_claims = extract_banned_claims(gl, bb_json, strip_notes=strip_notes)

    competitors: list[dict[str, Any]] = []
    for row in comp.get("landscape") or []:
        cname = clean_text(row.get("Competitor") or row.get("Brand / listing") or row.get("Name") or "", strip_notes=strip_notes)
        if not cname or brand_brain._is_placeholder(cname):
            continue
        entry: dict[str, Any] = {
            "name": cname,
            "positioning": clean_text(row.get("Positioning") or row.get("What it is") or "", strip_notes=strip_notes),
            "price_range": clean_text(row.get("Price Range") or row.get("Visible price") or "", strip_notes=strip_notes),
            "strengths": clean_text(row.get("What They Do Well") or "", strip_notes=strip_notes),
            "gap": clean_text(row.get("Gap We Can Own") or "", strip_notes=strip_notes),
        }
        if mode == "seo":
            curl = clean_text(row.get("URL") or row.get("Channel") or "")
            cdom = ""
            if "." in curl:
                try:
                    cdom = normalize_host(urllib.parse.urlsplit(normalize_public_url(curl)).netloc)
                except Exception:
                    cdom = ""
            entry["url"] = curl
            entry["domain"] = cdom
        competitors.append(entry)

    base: dict[str, Any] = {
        "brand_name": brand_name,
        "store_url": store_url,
        "category": clean_text(gl.get("category") or ident.get("category") or "consumer goods", strip_notes=strip_notes),
        "currency": currency,
        "market": market,
        "cod_allowed": cod_allowed,
        "entry_product": clean_text(prod.get("entry_product") or "", strip_notes=strip_notes),
        "price_range": clean_text(prod.get("price_range") or "", strip_notes=strip_notes),
        "best_sellers": [clean_text(x, strip_notes=strip_notes) for x in (prod.get("best_sellers") or [])],
        "offers": [clean_text(x, strip_notes=strip_notes) for x in (prod.get("bundles_offers") or [])],
        "usps": [clean_text(u, strip_notes=strip_notes) for u in (gl.get("usps") or ctx.get("usps") or []) if clean_text(u, strip_notes=strip_notes)],
        "key_phrases": [clean_text(p, strip_notes=strip_notes) for p in (gl.get("key_phrases") or []) if clean_text(p, strip_notes=strip_notes)],
        "voice": gl.get("voice") or {},
        "avatars": avatars,
        "competitors": competitors,
        "competitor_diff": [clean_text(x, strip_notes=strip_notes) for x in (comp.get("differentiation") or [])],
        "competitor_gaps": [clean_text(x, strip_notes=strip_notes) for x in (comp.get("gaps") or [])],
        "banned_claims": banned_claims,
        "story": clean_text(gl.get("story") or diag.get("about") or "", strip_notes=strip_notes),
        "elevator_pitch": clean_text(gl.get("elevator_pitch") or gl.get("story") or diag.get("about") or "", strip_notes=strip_notes),
        "brain_hash": brain_hash,
    }

    if mode == "landing":
        theme_raw = read_json(root / "brand_theme.json", {})
        theme_json: dict[str, Any] = theme_raw if isinstance(theme_raw, dict) else {}
        assets_idx = brand_brain.sync_assets_index(root)
        asset_list: list[dict[str, str]] = []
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
        catalog: list[dict[str, Any]] = []
        for idx, p in enumerate(prod.get("catalog") or []):
            p_price = clean_text(p.get("price") or "", strip_notes=True)
            pname_l = str(p.get("name") or "").lower()
            matched = [a for a in asset_list if a["product_group"].lower() in pname_l or pname_l in a["product_group"].lower()]
            catalog.append({
                **{k: clean_text(v, strip_notes=True) for k, v in p.items()},
                "id": safe_slug(p.get("name") or f"sku-{idx + 1}", f"sku-{idx + 1}", max_len=56),
                "price_num": parse_price_number(p_price),
                "images": (matched or asset_list[:3])[:5],
            })
        verified_quotes: list[dict[str, Any]] = []
        for av in avatars:
            if av.get("grounded") and av.get("quotes"):
                for q in av["quotes"]:
                    cq = clean_text(q, strip_notes=True)
                    m = re.match(r'^["\u201c](.+?)["\u201d]\s*\(([^)]+)\)\s*$', cq)
                    verified_quotes.append({
                        "quote": m.group(1).strip() if m else cq.strip('" '),
                        "author": m.group(2).strip() if m else (av.get("name") or "Customer"),
                        "grounded": True,
                    })
        typo = gl.get("typography") or {}
        base.update({
            "shopify_domain": str(ident.get("shopify_domain") or ident.get("store_domain") or "").strip(),
            "payment_badge": payment_badge,
            "hero_product": clean_text(prod.get("hero_product") or (catalog[0]["name"] if catalog else f"{brand_name} Core Product"), strip_notes=True),
            "catalog": catalog,
            "verified_quotes": verified_quotes,
            "palette": resolve_palette(gl, theme_json),
            "typography": {
                "heading": clean_text(typo.get("Headings") or typo.get("Display") or typo.get("Primary") or "Georgia, 'Times New Roman', serif", strip_notes=True),
                "body": clean_text(typo.get("Body") or typo.get("UI") or "-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, sans-serif", strip_notes=True),
            },
            "assets": asset_list,
            "logo": assets_idx.get("logo"),
        })
        return base

    # mode == "seo"
    owned_hosts: set[str] = set()
    if store_url:
        owned_hosts.add(normalize_host(urllib.parse.urlsplit(store_url).netloc))
    if ident.get("store_domain"):
        owned_hosts.add(normalize_host(str(ident["store_domain"]).split("/")[0]))
    aliases: list[str] = [brand_name]
    for h in owned_hosts:
        if h:
            aliases.append(h)
            stem = h.split(".")[0]
            if len(stem) >= 4:
                aliases.append(stem)
    compact_name = re.sub(r"[\s_-]+", "", brand_name)
    if len(compact_name) >= 4:
        aliases.append(compact_name)
    for al in ident.get("aliases") or []:
        if str(al).strip():
            aliases.append(clean_text(al))
    seen_al: set[str] = set()
    clean_aliases: list[str] = []
    for a in aliases:
        al = a.strip()
        if al and al.lower() not in seen_al:
            seen_al.add(al.lower())
            clean_aliases.append(al)

    if not competitors:
        raw_comp_md = brand_brain._read_text(root, "competitors.md")
        for line in raw_comp_md.splitlines():
            m = re.match(r"^[-*]\s+([^:]{2,50}):\s*(.+)$", line.strip())
            if m:
                cname = clean_text(m.group(1).strip("* "))
                if cname and not brand_brain._is_placeholder(cname):
                    competitors.append({
                        "name": cname, "url": "", "domain": "",
                        "positioning": clean_text(m.group(2)),
                        "price_range": "", "strengths": "",
                        "gap": clean_text((comp.get("differentiation") or [""])[0]),
                    })

    seo_catalog: list[dict[str, Any]] = []
    for p in prod.get("catalog") or []:
        p_price = clean_text(p.get("price") or "")
        seo_catalog.append({
            **{k: clean_text(v) for k, v in p.items()},
            "price_num": parse_price_number(p_price),
            "price_currency": detect_currency(p_price, currency) if p_price else currency,
        })

    base.update({
        "aliases": clean_aliases,
        "owned_hosts": owned_hosts,
        "hero_product": clean_text(prod.get("hero_product") or ctx.get("hero_product") or (seo_catalog[0]["name"] if seo_catalog else f"{brand_name} Core Product")),
        "catalog": seo_catalog,
        "policy_texts": policy_texts,
        "colors": gl.get("colors") or ctx.get("colors") or [],
        "typography": gl.get("typography") or {},
        "recent_changes": brand_brain.parse_recent_changes(root),
        "diagnosis": diag,
    })
    return base
