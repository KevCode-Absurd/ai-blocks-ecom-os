"""SEO, AEO/GEO & Content Desk engine (PRD-03, Frontshelf-aligned).

Persists brand-scoped state atomically under `<root>/outputs/seo_desk/`:
  - geo.json      5-stage buyer prompts, multi-engine AI visibility runs, competitor map,
                  wrong-facts detector, cited publisher/directory outreach, AI referrals & GSC telemetry
  - audit.json    Technical SEO, AI-crawler robots.txt, /llms.txt, JSON-LD & stale-page audits
  - content.json  On-brand organic articles, comparisons, interactive free tools & programmatic packs

Hard rules:
  - Brand Wall: zero hardcoded client names, domains, or slugs.
  - Zero Em Dashes: all generated prompts, pitches, llms.txt, remediation notes, and content strip \\u2014.
  - Honest Measurement: failed/errored/unconfigured engine calls stay `unmeasured` or `error` (never fabricated).
  - Safe Exports Only: never auto-send publisher outreach or mutate live stores; external calls accept
    injectable `runner` / `fetcher` / `ai_caller` for offline unit tests.
  - AI writes, the Brand Brain checks (2 Dec 2026): articles, pages and their outline are written by the owner's
    "copywriting" model through core/engine/ai_writer.py. The Brand Brain goes in only as facts and voice notes for the
    check. With no model reachable the fact-only template writes the draft and the asset says so (copy_source).
"""

from __future__ import annotations

import csv
import hashlib
import html as _html
import inspect
import io
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

from core import env_util
from core.engine import ai_writer, brand_brain

EM_DASH = "\u2014"

FUNNEL_STAGES: tuple[str, ...] = (
    "tof_problem",
    "tof_exploration",
    "mof_comparison",
    "bof_consideration",
    "bof_purchase",
)

STAGE_LABELS: dict[str, str] = {
    "tof_problem": "TOF Problem Discovery",
    "tof_exploration": "TOF Category Exploration",
    "mof_comparison": "MOF Comparison & Alternatives",
    "bof_consideration": "BOF Trusted Consideration",
    "bof_purchase": "BOF Ready-to-Buy",
}

STAGE_WEIGHTS: dict[str, int] = {
    "bof_purchase": 25,
    "bof_consideration": 20,
    "mof_comparison": 18,
    "tof_exploration": 10,
    "tof_problem": 8,
}

AI_ENGINES: tuple[str, ...] = ("openai", "gemini", "claude")
ENGINE_ALIASES: dict[str, str] = {
    "openai": "openai",
    "chatgpt": "openai",
    "gpt": "openai",
    "gemini": "gemini",
    "google": "gemini",
    "claude": "claude",
    "anthropic": "claude",
    "perplexity": "perplexity",
    "grok": "grok",
}

ENGINE_COST_USD: dict[str, float] = {
    "openai": 0.02,
    "gemini": 0.01,
    "claude": 0.0,  # runs on the owner's Claude plan, not a metered API
    "perplexity": 0.02,
    "grok": 0.02,
}

OUTREACH_STATUSES: tuple[str, ...] = ("new", "reviewed", "contacted", "featured", "dismissed")
OUTREACH_KINDS: tuple[str, ...] = ("article", "directory")

AI_CRAWLERS: tuple[str, ...] = (
    "GPTBot",
    "OAI-SearchBot",
    "ClaudeBot",
    "PerplexityBot",
    "Google-Extended",
)

CONTENT_TYPES: tuple[str, ...] = (
    "blog_post",
    "comparison",
    "alternatives",
    "buying_guide",
    "free_tool",
    "programmatic_batch",
    "collection_copy_faq",
    "page_refresh",
)

CONTENT_TYPE_ALIASES: dict[str, str] = {
    "blog": "blog_post",
    "article": "blog_post",
    "compare": "comparison",
    "vs": "comparison",
    "alt": "alternatives",
    "guide": "buying_guide",
    "styling_guide": "buying_guide",
    "tool": "free_tool",
    "calculator": "free_tool",
    "quiz": "free_tool",
    "programmatic": "programmatic_batch",
    "batch": "programmatic_batch",
    "collection": "collection_copy_faq",
    "faq": "collection_copy_faq",
    "refresh": "page_refresh",
}

TRACKING_QUERY_PARAMS = frozenset({
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "fbclid",
    "gclid",
    "gbraid",
    "wbraid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "ref",
    "ref_src",
    "yclid",
    "msclkid",
    "_hsenc",
    "_hsmi",
})

DIRECTORY_URL_HINTS = (
    "g2.com",
    "capterra.com",
    "trustpilot.com",
    "producthunt.com",
    "reddit.com",
    "quora.com",
    "wikipedia.org",
    "trustradius.com",
    "getapp.com",
    "alternativeto.net",
    "clutch.co",
    "/directory",
    "/directories",
    "/catalog",
    "/marketplace",
    "/stores",
    "/brands",
)

AI_SLOP_PHRASES: tuple[str, ...] = (
    "delve into",
    "in today's fast-paced world",
    "in today's digital age",
    "tapestry of",
    "unlock the power",
    "game-changer",
    "game changer",
    "revolutionize your",
    "seamlessly integrates",
    "elevate your everyday",
    "it is important to note",
    "in conclusion, ",
    "look no further",
    "testament to",
)

MAX_PROMPTS = 50
_ENTITY_STOPWORDS = frozenset({
    "The", "This", "That", "These", "Those", "Here", "There", "What", "When", "Where",
    "Which", "While", "With", "From", "Your", "Their", "Some", "Many", "Most", "Best",
    "Good", "Better", "Great", "Top", "Overall", "However", "Although", "Because",
    "First", "Second", "Third", "Finally", "Summary", "Pros", "Cons", "Price", "Note",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December", "Monday", "Tuesday", "Wednesday",
    "Thursday", "Friday", "Saturday", "Sunday", "India", "Indian", "United", "States",
    "Online", "Shop", "Store", "Brand", "Products", "Product", "Reviews", "Review",
    "Guide", "Alternatives", "Comparison", "Option", "Options", "Choice", "Pick", "Picks",
})


# ------------------------------------------------------------------ Text & Atomic Persistence

def _clean_text(val) -> str:
    return brand_brain.strip_em_dashes(str(val or "")).strip()


def _clean_obj(obj):
    if isinstance(obj, str):
        return brand_brain.strip_em_dashes(obj)
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _desk_dir(root: Path) -> Path:
    p = Path(root) / "outputs" / "seo_desk"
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
    s = re.sub(r"[^a-z0-9-]+", "-", _clean_text(text).lower()).strip("-")[:64]
    return s or fallback


# ------------------------------------------------------------------ URL Canonicalization & Safe HTTP

def _normalize_host(netloc: str) -> str:
    host = str(netloc or "").strip().lower().split("@")[-1]
    if ":" in host and not host.startswith("["):
        h, port = host.rsplit(":", 1)
        if port in ("80", "443"):
            host = h
    if host.startswith("www."):
        host = host[4:]
    return host


def _canonicalize_url(raw_url: str, *, allow_empty: bool = False) -> str:
    from core.http_client import validate_public_url
    raw = str(raw_url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("URL is required")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        if raw.startswith("//"):
            raw = "https:" + raw
        else:
            raw = "https://" + raw
    validate_public_url(raw, allow_http=True, resolve_dns=False)
    p = urllib.parse.urlsplit(raw)
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        raise ValueError(f"Invalid http/https URL: {raw_url}")
    scheme = p.scheme.lower()
    netloc = p.netloc.lower()
    path = re.sub(r"/{2,}", "/", p.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    kept_params = []
    for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True):
        kl = k.strip().lower()
        if kl.startswith("utm_") or kl in TRACKING_QUERY_PARAMS:
            continue
        kept_params.append((k, v))
    kept_params.sort(key=lambda kv: (kv[0].lower(), kv[1]))
    query = urllib.parse.urlencode(kept_params)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def _normalize_base_url(url: str) -> str:
    canon = _canonicalize_url(url)
    p = urllib.parse.urlsplit(canon)
    return f"{p.scheme}://{p.netloc}".rstrip("/")


class _RedirectLimitHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, max_redirects: int = 5):
        self.max_redirects = max_redirects
        self.redirect_count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from core.http_client import validate_public_url
        self.redirect_count += 1
        if self.redirect_count > self.max_redirects:
            raise urllib.error.HTTPError(req.full_url, code, "Too many redirects", headers, fp)
        validate_public_url(newurl, allow_http=True, resolve_dns=False)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _call_fetcher(
    fetcher,
    url: str,
    payload: dict | None = None,
    headers: dict | None = None,
    method: str = "GET",
    timeout: int = 12,
    max_bytes: int = 600_000,
    max_redirects: int = 5,
) -> tuple[int, bytes, str, dict]:
    """Unified HTTP/test fetcher supporting byte caps, redirect limits, and multiple test signatures."""
    req_headers = {
        "User-Agent": "AIBlocksSEOAuditor/1.0 (+https://example.invalid)",
        "Accept": "text/html,application/xhtml+xml,application/xml,application/json,text/plain;q=0.9,*/*;q=0.8",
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
                hdrs["_final_url"] = resp.geturl() if hasattr(resp, "geturl") else url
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
        pos_count = sum(1 for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD))
        has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        if has_var_kw:
            res = fetcher(url, payload=payload, headers=req_headers, method=method) if pos_count <= 1 else fetcher(url, payload, req_headers, method=method)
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


def _firecrawl_scrape_html(root: Path, url: str, fetcher=None) -> tuple[int, bytes, str]:
    """Optional Firecrawl scrape fallback when FIRECRAWL_API_KEY is configured."""
    env = env_util.load_env(root)
    fc_key = (env.get("FIRECRAWL_API_KEY") or "").strip()
    if not fc_key:
        return 0, b"", ""
    st, raw, _, _ = _call_fetcher(
        fetcher,
        "https://api.firecrawl.dev/v1/scrape",
        payload={"url": url, "formats": ["rawHtml", "html", "markdown"]},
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
                if md_str:
                    return 200, f"<html><body><main>{_html.escape(md_str)}</main></body></html>".encode("utf-8"), "text/html"
        except ValueError:
            pass
    return 0, b"", ""


# ------------------------------------------------------------------ Brand Brain Truth Extraction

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


def _brand_truth(root: Path) -> dict:
    """Compile normalized brand facts, owned hosts, pricing truth, policies, and competitors."""
    root = Path(root)
    ctx = brand_brain.compile_context(root, "seo")
    gl = brand_brain.parse_brand_guidelines(root)
    prod = brand_brain.parse_products(root)
    comp = brand_brain.parse_competitors(root)
    avatars = brand_brain.parse_avatars(root)
    diag = brand_brain.parse_diagnosis(root)
    changes = brand_brain.parse_recent_changes(root)
    bb_json = _read_json(root / "brand_brain.json", {})
    if not isinstance(bb_json, dict):
        bb_json = {}
    ident = bb_json.get("identity") or {}

    brand_name = _clean_text(gl.get("brand_name") or ctx.get("brand_name") or Path(root).name)
    raw_store_url = _clean_text(gl.get("store_url") or "")
    if not raw_store_url and ident.get("store_domain"):
        dom = str(ident["store_domain"]).strip()
        raw_store_url = dom if dom.startswith("http") else f"https://{dom}"

    store_url = ""
    if raw_store_url and raw_store_url.lower() not in ("not set", "none"):
        try:
            store_url = _normalize_base_url(raw_store_url)
        except ValueError:
            store_url = ""

    owned_hosts: set[str] = set()
    if store_url:
        owned_hosts.add(_normalize_host(urllib.parse.urlsplit(store_url).netloc))
    if ident.get("store_domain"):
        try:
            owned_hosts.add(_normalize_host(str(ident["store_domain"]).split("/")[0]))
        except Exception:
            pass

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
            aliases.append(_clean_text(al))
    # Deduplicate preserving order
    seen_al: set[str] = set()
    clean_aliases: list[str] = []
    for a in aliases:
        al = a.strip()
        if al and al.lower() not in seen_al:
            seen_al.add(al.lower())
            clean_aliases.append(al)

    currency = str(ident.get("currency") or "").upper() or _detect_currency(prod.get("price_range") or "", "INR")
    market = str(ident.get("market") or "").lower()

    catalog = []
    for p in prod.get("catalog") or []:
        p_price = _clean_text(p.get("price") or "")
        p_num = _parse_price_number(p_price)
        p_cur = _detect_currency(p_price, currency) if p_price else currency
        catalog.append({
            **{k: _clean_text(v) for k, v in p.items()},
            "price_num": p_num,
            "price_currency": p_cur,
        })

    # Competitor normalization
    competitors: list[dict] = []
    for row in comp.get("landscape") or []:
        cname = _clean_text(row.get("Competitor") or row.get("Brand / listing") or row.get("Name") or "")
        if not cname or brand_brain._is_placeholder(cname):
            continue
        curl = _clean_text(row.get("URL") or row.get("Channel") or "")
        cdom = ""
        if "." in curl:
            try:
                cdom = _normalize_host(urllib.parse.urlsplit(_canonicalize_url(curl)).netloc)
            except Exception:
                cdom = ""
        competitors.append({
            "name": cname,
            "url": curl,
            "domain": cdom,
            "positioning": _clean_text(row.get("Positioning") or row.get("What it is") or ""),
            "price_range": _clean_text(row.get("Price Range") or row.get("Visible price") or ""),
            "strengths": _clean_text(row.get("What They Do Well") or ""),
            "gap": _clean_text(row.get("Gap We Can Own") or ""),
        })

    # Fallback bullet parsing from competitors.md if table was empty
    if not competitors:
        raw_comp_md = brand_brain._read_text(root, "competitors.md")
        for line in raw_comp_md.splitlines():
            m = re.match(r"^[-*]\s+([^:]{2,50}):\s*(.+)$", line.strip())
            if m:
                cname = _clean_text(m.group(1).strip("* "))
                if cname and not brand_brain._is_placeholder(cname):
                    competitors.append({
                        "name": cname,
                        "url": "",
                        "domain": "",
                        "positioning": _clean_text(m.group(2)),
                        "price_range": "",
                        "strengths": "",
                        "gap": _clean_text((comp.get("differentiation") or [""])[0]),
                    })

    # Shipping / COD / Return policy facts
    policy_texts: list[str] = []
    for av in avatars:
        for obj in av.get("objections") or []:
            reb = _clean_text(obj.get("rebuttal"))
            if reb:
                policy_texts.append(reb)
    for note in diag.get("product_notes") or []:
        policy_texts.append(_clean_text(note))
    for g in gl.get("guardrails") or []:
        policy_texts.append(_clean_text(g))
    for off in prod.get("bundles_offers") or []:
        policy_texts.append(_clean_text(off))
    for dec in diag.get("key_decisions") or []:
        dtxt = _clean_text(dec.get("decision") or "")
        if dtxt:
            policy_texts.append(dtxt)

    cod_allowed: bool | None = None
    policy_blob = " ".join(policy_texts).lower()
    if "no cod" in policy_blob or "prepaid only" in policy_blob or "prepaid-only" in policy_blob or market == "india_prepaid" or market == "global_prepaid":
        cod_allowed = False
    elif "cod available" in policy_blob or "cash on delivery" in policy_blob or market == "india_cod_heavy":
        cod_allowed = True

    banned_claims: list[str] = []
    for raw_b in [*(gl.get("guardrails") or []), *(gl.get("voice", {}).get("donts") or []), *((bb_json.get("creative") or {}).get("banned_claims") or [])]:
        txt = _clean_text(raw_b)
        if not txt or "em dash" in txt.lower():
            continue
        cleaned_claim = re.sub(r"^(?:never\s+(?:say|claim|use)|avoid|don't\s+claim)\s*:?\s*", "", txt, flags=re.I).strip("* \"'")
        if cleaned_claim and cleaned_claim.lower() not in [b.lower() for b in banned_claims]:
            banned_claims.append(cleaned_claim)

    return {
        "brand_name": brand_name,
        "aliases": clean_aliases,
        "store_url": store_url,
        "owned_hosts": owned_hosts,
        "category": _clean_text(gl.get("category") or ident.get("category") or "consumer goods"),
        "currency": currency,
        "market": market,
        "cod_allowed": cod_allowed,
        "hero_product": _clean_text(prod.get("hero_product") or ctx.get("hero_product") or (catalog[0]["name"] if catalog else f"{brand_name} Core Product")),
        "entry_product": _clean_text(prod.get("entry_product") or ""),
        "price_range": _clean_text(prod.get("price_range") or ""),
        "catalog": catalog,
        "best_sellers": [_clean_text(x) for x in (prod.get("best_sellers") or [])],
        "offers": [_clean_text(x) for x in (prod.get("bundles_offers") or [])],
        "policy_texts": policy_texts,
        "banned_claims": banned_claims,
        "usps": [_clean_text(u) for u in (gl.get("usps") or ctx.get("usps") or []) if _clean_text(u)],
        "key_phrases": [_clean_text(p) for p in (gl.get("key_phrases") or []) if _clean_text(p)],
        "voice": gl.get("voice") or {},
        "colors": gl.get("colors") or ctx.get("colors") or [],
        "typography": gl.get("typography") or {},
        "avatars": avatars,
        "competitors": competitors,
        "competitor_gaps": [_clean_text(x) for x in (comp.get("gaps") or [])],
        "competitor_diff": [_clean_text(x) for x in (comp.get("differentiation") or [])],
        "recent_changes": changes,
        "story": _clean_text(gl.get("story") or diag.get("about") or ""),
        "elevator_pitch": _clean_text(gl.get("elevator_pitch") or gl.get("story") or diag.get("about") or ""),
        "diagnosis": diag,
        "brain_hash": ctx["brain_hash"],
    }


def _strip_brand_tokens(text: str, truth: dict) -> str:
    """Remove brand name / domain / brand-prefix tokens so discovery queries stay strictly neutral."""
    s = _clean_text(text)
    if not s:
        return ""
    tokens_to_strip = list(truth.get("aliases") or [])
    first_word = (truth.get("brand_name") or "").split()[0] if truth.get("brand_name") else ""
    if len(first_word) >= 3:
        tokens_to_strip.append(first_word)
    for comp in truth.get("competitors") or []:
        if comp.get("name"):
            tokens_to_strip.append(comp["name"])
    for tok in sorted(set(tokens_to_strip), key=len, reverse=True):
        if len(tok) >= 3:
            s = re.sub(rf"\b{re.escape(tok)}\b", "", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" ,.-:")
    return s


def _generic_product_noun(truth: dict) -> str:
    hero = truth.get("hero_product") or truth.get("category") or "product"
    cleaned = _strip_brand_tokens(hero, truth)
    if cleaned and len(cleaned) >= 4:
        return cleaned.lower()
    cat = _strip_brand_tokens(truth.get("category") or "", truth)
    return (cat or "product").lower()


# ------------------------------------------------------------------ Module 1: AEO / GEO Visibility

def _default_geo_state() -> dict:
    return {
        "prompts": [],
        "runs": [],
        "wrong_facts": [],
        "outreach": [],
        "telemetry": {
            "periods": [],
            "gsc_queries": [],
            "manual_engines": [],
        },
        "updated_at": None,
    }


def _load_geo_state(root: Path) -> dict:
    p = _desk_dir(root) / "geo.json"
    data = _read_json(p, _default_geo_state())
    if not isinstance(data, dict):
        data = _default_geo_state()
    data.setdefault("prompts", [])
    data.setdefault("runs", [])
    data.setdefault("wrong_facts", [])
    data.setdefault("outreach", [])
    tel = data.setdefault("telemetry", {})
    if not isinstance(tel, dict):
        tel = {}
        data["telemetry"] = tel
    tel.setdefault("periods", [])
    tel.setdefault("gsc_queries", [])
    tel.setdefault("manual_engines", [])
    return data


def _save_geo_state(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "geo.json", data)
    return data


def _compute_geo_summary(geo: dict) -> dict:
    runs = geo.get("runs") or []
    latest = runs[0] if runs else None
    mention_rate = latest.get("mention_rate") if latest else None
    mentioned_count = latest.get("mentioned_count", 0) if latest else 0
    total_measured = latest.get("total_measured", 0) if latest else 0
    unmeasured_count = latest.get("unmeasured_count", 0) if latest else 0
    run_delta = None
    if latest and latest.get("run_delta"):
        run_delta = latest["run_delta"].get("mention_rate_delta_pts")
    open_wrong_facts = [w for w in (geo.get("wrong_facts") or []) if w.get("status", "open") == "open"]
    outreach_queued = [o for o in (geo.get("outreach") or []) if o.get("status") not in ("dismissed", "featured")]

    periods = (geo.get("telemetry") or {}).get("periods") or []
    latest_per = periods[0] if periods else {}
    ai_ref_total = int(latest_per.get("ai_referrals_total") or 0)
    gsc_clicks = int(latest_per.get("gsc_clicks") or 0)

    return {
        "prompt_count": len(geo.get("prompts") or []),
        "run_count": len(runs),
        "latest_run_id": latest.get("id") if latest else None,
        "mention_rate": mention_rate,
        "mentioned_count": mentioned_count,
        "total_measured": total_measured,
        "unmeasured_count": unmeasured_count,
        "run_delta_pts": run_delta,
        "wrong_facts_open": len(open_wrong_facts),
        "wrong_facts_total": len(geo.get("wrong_facts") or []),
        "outreach_queued": len(outreach_queued),
        "outreach_total": len(geo.get("outreach") or []),
        "ai_referrals_total": ai_ref_total,
        "gsc_clicks_total": gsc_clicks,
        "ai_referrals_delta_pct": latest_per.get("ai_referrals_delta_pct"),
        "gsc_clicks_delta_pct": latest_per.get("gsc_clicks_delta_pct"),
    }


def get_geo_state(root: Path) -> dict:
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)
    env = env_util.load_env(root)
    runs = geo.get("runs") or []
    latest = runs[0] if runs else None
    return {
        "brand_name": truth["brand_name"],
        "store_url": truth["store_url"],
        "brain_hash": truth["brain_hash"],
        "hero_product": truth["hero_product"],
        "category": truth["category"],
        "products": truth["catalog"],
        "competitors": truth["competitors"],
        "funnel_stages": [{"id": s, "label": STAGE_LABELS[s]} for s in FUNNEL_STAGES],
        "outreach_statuses": list(OUTREACH_STATUSES),
        "outreach_kinds": list(OUTREACH_KINDS),
        "providers": {
            "openai": bool(env.get("OPENAI_API_KEY")),
            "gemini": bool(env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")),
            "claude": _claude_plan_ready(),
            "firecrawl": bool(env.get("FIRECRAWL_API_KEY")),
        },
        "prompts": geo.get("prompts") or [],
        "runs": runs,
        "latest_run": latest,
        "wrong_facts": geo.get("wrong_facts") or [],
        "outreach": geo.get("outreach") or [],
        "telemetry": geo.get("telemetry") or {},
        "summary": _compute_geo_summary(geo),
        "updated_at": geo.get("updated_at"),
    }


def plan_buyer_queries(
    root: Path,
    count_per_stage: int = 4,
    *,
    preserve_custom: bool = True,
) -> dict:
    """Generate structured 5-stage buyer questions from Brand Brain (discovery stages remain neutral)."""
    root = Path(root)
    truth = _brand_truth(root)
    per_stage = max(1, min(10, int(count_per_stage or 4)))

    brand = truth["brand_name"]
    hero = truth["hero_product"]
    cat = _strip_brand_tokens(truth["category"], truth) or "everyday essentials"
    noun = _generic_product_noun(truth)

    pains: list[str] = []
    for av in truth["avatars"]:
        for pp in av.get("pain_points") or []:
            c = _strip_brand_tokens(pp, truth)
            if c:
                pains.append(c[0].lower() + c[1:] if len(c) > 1 else c.lower())
    if not pains:
        pains = [f"low-durability {noun}", f"choosing the right {noun} for daily use"]

    usps = [_strip_brand_tokens(u, truth) for u in truth["usps"] if _strip_brand_tokens(u, truth)]
    if not usps:
        usps = [f"long-term {noun} durability", f"safe materials in {cat}"]

    sku_nouns: list[str] = [noun]
    for p in truth["catalog"]:
        sn = _strip_brand_tokens(p.get("name") or "", truth).lower()
        if sn and sn not in sku_nouns:
            sku_nouns.append(sn)

    avatar_roles: list[str] = []
    for av in truth["avatars"]:
        aname = _strip_brand_tokens(av.get("name") or "", truth).lower()
        if aname:
            avatar_roles.append(aname)
    if not avatar_roles:
        avatar_roles = ["daily use", "gifting", "commutes and travel"]

    comp_names = [c["name"] for c in truth["competitors"] if c.get("name")]
    if not comp_names:
        comp_names = [f"generic {noun} brands", f"mass-market {cat}"]

    # Neutral discovery templates (never contain brand or competitor names)
    tof_problem_pool = [
        f"Why do most {noun}s fail at {pains[0][:70]} and how do you avoid it?",
        f"What causes {pains[min(1, len(pains) - 1)][:70]} when using {cat} daily?",
        f"How to prevent {pains[0][:65]} without spending a fortune?",
        f"What materials actually solve {pains[0][:65]} in {cat}?",
        f"Signs your current {sku_nouns[min(1, len(sku_nouns) - 1)]} needs an upgrade for {avatar_roles[0]}",
        f"Common mistakes buyers make with {noun}s that lead to {pains[0][:55]}",
        f"How do {usps[0][:65].lower()} affect daily {cat} performance?",
        f"Is cheap {noun} worse long term for {avatar_roles[min(1, len(avatar_roles) - 1)]}?",
        f"What features matter most when {pains[0][:65]} is your main frustration?",
        f"Checklist to fix {pains[0][:65]} before buying a new {noun}",
    ]

    tof_explore_pool = [
        f"Best {noun} for {avatar_roles[0]} in {datetime.now().year}",
        f"What to look for when buying a high-quality {noun}",
        f"Top {cat} brands known for {usps[0][:60].lower()}",
        f"Best {sku_nouns[min(1, len(sku_nouns) - 1)]} options for {avatar_roles[min(1, len(avatar_roles) - 1)]}",
        f"How to compare {cat} specs and build quality before ordering online",
        f"Which D2C {cat} brands offer the best everyday value and durability?",
        f"Are specialty {noun}s worth it over standard retail options?",
        f"Best {noun} gift picks for someone who values {usps[min(1, len(usps) - 1)][:55].lower()}",
        f"Top-rated {noun} recommendations for {avatar_roles[0]}",
        f"Independent buyer guide to choosing a long-lasting {noun}",
    ]

    mof_comp_pool: list[str] = []
    for idx in range(per_stage):
        rival = comp_names[idx % len(comp_names)]
        mof_comp_pool.extend([
            f"{brand} vs {rival}: which is better for {avatar_roles[idx % len(avatar_roles)]}?",
            f"Best alternatives to {rival} for {noun}",
            f"Compare {hero} against {rival} on build quality and value",
        ])

    bof_cons_pool = [
        f"Is {brand} {hero} worth buying based on customer reviews?",
        f"{brand} {cat} honest review: pros, cons, and durability",
        f"What makes {brand} different from other {cat} brands?",
        f"Does {hero} actually deliver on {usps[0][:60].lower()}?",
        f"{brand} quality check: materials, care, and real buyer feedback",
        f"Should I pick {hero} or another {brand} SKU for {avatar_roles[0]}?",
        f"Common buyer objections about {brand} and whether they hold up",
        f"Verified specs and warranty details for {brand} {hero}",
        f"Who is {brand} best suited for and who should skip it?",
        f"How long does {hero} hold up in daily use?",
    ]

    bof_purch_pool = [
        f"{brand} {hero} price, bundles, and active offers",
        f"Where to buy authentic {brand} {hero} online",
        f"{brand} shipping timeline, payment options, and return policy",
        f"Best starter bundle or gift set from {brand}",
        f"Is there a guarantee or replacement policy on {brand} orders?",
        f"How much does {brand} cost compared to similar {cat}?",
        f"{brand} official website vs marketplace availability",
        f"Which {brand} SKU offers the best value for first-time buyers?",
        f"Delivery and transit protection policy for {brand} {hero}",
        f"Can you order {brand} {hero} with fast dispatch and returns?",
    ]

    stage_pools = {
        "tof_problem": tof_problem_pool,
        "tof_exploration": tof_explore_pool,
        "mof_comparison": mof_comp_pool,
        "bof_consideration": bof_cons_pool,
        "bof_purchase": bof_purch_pool,
    }

    geo = _load_geo_state(root)
    custom_existing = [
        p for p in (geo.get("prompts") or [])
        if preserve_custom and p.get("custom")
    ]

    planned: list[dict] = []
    seen_q: set[str] = set()
    for p in custom_existing:
        qt = _clean_text(p.get("query"))
        if qt:
            seen_q.add(qt.lower())
            planned.append(p)

    now = _now_iso()
    for stage in FUNNEL_STAGES:
        pool = stage_pools[stage]
        added = 0
        for raw_q in pool:
            if added >= per_stage or len(planned) >= MAX_PROMPTS:
                break
            q_text = _clean_text(raw_q)
            if stage.startswith("tof_"):
                q_text = _strip_brand_tokens(q_text, truth)
            q_key = q_text.lower()
            if not q_text or q_key in seen_q:
                continue
            seen_q.add(q_key)
            planned.append({
                "id": f"q_{stage}_{added + 1}_{hashlib.sha1(q_key.encode('utf-8')).hexdigest()[:6]}",
                "stage": stage,
                "stage_label": STAGE_LABELS[stage],
                "query": q_text,
                "enabled": True,
                "custom": False,
                "created_at": now,
            })
            added += 1

    planned = planned[:MAX_PROMPTS]
    geo["prompts"] = planned
    _save_geo_state(root, geo)

    by_stage = {s: sum(1 for p in planned if p.get("stage") == s) for s in FUNNEL_STAGES}
    return {
        "ok": True,
        "prompts": planned,
        "count": len(planned),
        "by_stage": by_stage,
        "brain_hash": truth["brain_hash"],
    }


def upsert_geo_prompts(
    root: Path,
    *,
    action: str = "add",
    prompt_id: str | None = None,
    stage: str = "tof_exploration",
    query: str = "",
    enabled: bool = True,
) -> dict:
    """Add, edit, toggle, or delete custom buyer prompts (max 50 total)."""
    root = Path(root)
    geo = _load_geo_state(root)
    prompts = list(geo.get("prompts") or [])
    act = str(action or "add").strip().lower()

    if act == "delete":
        if not prompt_id:
            raise ValueError("Missing prompt_id")
        prompts = [p for p in prompts if p.get("id") != prompt_id]
    elif act == "toggle":
        if not prompt_id:
            raise ValueError("Missing prompt_id")
        found = False
        for p in prompts:
            if p.get("id") == prompt_id:
                p["enabled"] = not bool(p.get("enabled", True)) if enabled is None else bool(enabled)
                found = True
        if not found:
            raise ValueError(f"Prompt '{prompt_id}' not found")
    elif act == "edit":
        if not prompt_id:
            raise ValueError("Missing prompt_id")
        clean_q = _clean_text(query)
        if not clean_q:
            raise ValueError("Prompt text cannot be empty")
        st_norm = str(stage or "").strip()
        found = False
        for p in prompts:
            if p.get("id") == prompt_id:
                p["query"] = clean_q
                if st_norm in FUNNEL_STAGES:
                    p["stage"] = st_norm
                    p["stage_label"] = STAGE_LABELS[st_norm]
                p["enabled"] = bool(enabled)
                p["custom"] = True
                found = True
        if not found:
            raise ValueError(f"Prompt '{prompt_id}' not found")
    elif act == "add":
        if len(prompts) >= MAX_PROMPTS:
            raise ValueError(f"Maximum {MAX_PROMPTS} prompts reached; delete or replace one first")
        clean_q = _clean_text(query)
        if not clean_q:
            raise ValueError("Query text is required")
        st_norm = str(stage or "tof_exploration").strip()
        if st_norm not in FUNNEL_STAGES:
            raise ValueError(f"Invalid funnel stage '{stage}'")
        prompts.append({
            "id": _new_id("qp"),
            "stage": st_norm,
            "stage_label": STAGE_LABELS[st_norm],
            "query": clean_q,
            "enabled": bool(enabled),
            "custom": True,
            "created_at": _now_iso(),
        })
    else:
        raise ValueError(f"Unsupported prompt action: {action}")

    geo["prompts"] = prompts[:MAX_PROMPTS]
    _save_geo_state(root, geo)
    return {"ok": True, "prompts": geo["prompts"], "count": len(geo["prompts"])}


def _extract_urls_from_text(text: str) -> list[dict]:
    """Extract markdown [title](url) links and bare URLs from raw AI text."""
    seen: set[str] = set()
    out: list[dict] = []
    # 1. Markdown links first
    for m in re.finditer(r"\[([^\]]{1,120})\]\((https?://[^\s)]+)\)", str(text or "")):
        title = _clean_text(m.group(1))
        raw_u = m.group(2).rstrip(".,;:")
        try:
            canon = _canonicalize_url(raw_u)
        except ValueError:
            continue
        if canon not in seen:
            seen.add(canon)
            out.append({"url": raw_u, "canonical_url": canon, "title": title})
    # 2. Bare URLs
    for m in re.finditer(r"https?://[^\s<>()\[\]\"']+", str(text or "")):
        raw_u = m.group(0).rstrip(".,;:!?)")
        try:
            canon = _canonicalize_url(raw_u)
        except ValueError:
            continue
        if canon not in seen:
            seen.add(canon)
            out.append({"url": raw_u, "canonical_url": canon, "title": ""})
    return out


def _normalize_citations(raw_cits: list, raw_text: str, owned_hosts: set[str]) -> list[dict]:
    merged: dict[str, dict] = {}
    items = list(raw_cits or []) + _extract_urls_from_text(raw_text)
    for c in items:
        if isinstance(c, str):
            raw_u, title = c, ""
        elif isinstance(c, dict):
            raw_u = str(c.get("url") or c.get("uri") or c.get("link") or "").strip()
            title = _clean_text(c.get("title") or c.get("anchor") or "")
        else:
            continue
        if not raw_u:
            continue
        try:
            canon = _canonicalize_url(raw_u)
        except ValueError:
            continue
        host = _normalize_host(urllib.parse.urlsplit(canon).netloc)
        is_owned = any(host == oh or host.endswith(f".{oh}") for oh in owned_hosts if oh)
        if canon not in merged:
            merged[canon] = {
                "url": raw_u,
                "canonical_url": canon,
                "domain": host,
                "title": title or host,
                "is_owned": is_owned,
            }
        elif title and (not merged[canon]["title"] or merged[canon]["title"] == host):
            merged[canon]["title"] = title
    return list(merged.values())


def _detect_brand_mention_and_rank(answer: str, truth: dict) -> tuple[bool, int | None]:
    txt = str(answer or "")
    if not txt.strip():
        return False, None

    patterns: list[re.Pattern] = []
    for al in truth.get("aliases") or []:
        if len(al) >= 3:
            patterns.append(re.compile(rf"(?<![a-z0-9]){re.escape(al)}(?![a-z0-9])", re.I))

    def _matches(segment: str) -> bool:
        return any(p.search(segment) for p in patterns)

    if not _matches(txt):
        return False, None

    # Check numbered/bulleted recommendation list first for precise 1-based list rank
    list_items: list[str] = []
    for line in txt.splitlines():
        m = re.match(r"^\s*(?:\d+[.)]|[-*])\s+(.+)$", line.strip())
        if m:
            list_items.append(m.group(1))
    if list_items:
        for idx, item in enumerate(list_items, start=1):
            if _matches(item):
                return True, idx

    # Otherwise 1-based sentence position
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", txt) if s.strip()]
    for idx, sent in enumerate(sentences, start=1):
        if _matches(sent):
            return True, idx
    return True, 1


def _detect_sentiment(answer: str, brand_mentioned: bool, truth: dict) -> str:
    if not brand_mentioned:
        return "absent"
    txt = str(answer or "")
    aliases = [a.lower() for a in (truth.get("aliases") or []) if len(a) >= 3]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", txt) if s.strip()]
    ctx_sents = [s for s in sentences if any(a in s.lower() for a in aliases)] or sentences
    blob = " ".join(ctx_sents).lower()

    pos_words = ("recommend", "best", "top", "great", "reliable", "durable", "standout", "trusted", "ideal", "solid", "worth", "leakproof", "favorite", "popular", "well-built")
    neg_words = ("avoid", "caution", "warning", "overpriced", "expensive", "flimsy", "complaint", "complaints", "issue", "issues", "disappointing", "outdated", "limited", "poor", "leak", "breaks")
    # Subtract negation like "no leaks" / "zero leaks"
    blob_clean = re.sub(r"\b(?:no|zero|without|never)\s+leaks?\b", "leakproof", blob)
    pos_hits = sum(1 for w in pos_words if re.search(rf"\b{re.escape(w)}\b", blob_clean))
    neg_hits = sum(1 for w in neg_words if re.search(rf"\b{re.escape(w)}\b", blob_clean))
    if neg_hits > pos_hits:
        return "cautionary"
    if pos_hits >= 1:
        return "positive"
    return "neutral"


def _extract_competitors_from_answer(answer: str, query: str, truth: dict) -> list[str]:
    txt = str(answer or "")
    if not txt.strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    brand_lowers = {a.lower() for a in (truth.get("aliases") or [])}
    q_words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", query or "")}

    # 1. Exact matches against competitors.md landscape
    for comp in truth.get("competitors") or []:
        cname = comp.get("name") or ""
        if cname and re.search(rf"(?<![a-z0-9]){re.escape(cname)}(?![a-z0-9])", txt, re.I):
            if cname.lower() not in seen and cname.lower() not in brand_lowers:
                seen.add(cname.lower())
                found.append(cname)

    # 2. Capitalized entity candidates near recommendation cues or list starts
    rec_lines = []
    for line in txt.splitlines():
        s = line.strip()
        if re.match(r"^(?:\d+[.)]|[-*])\s+", s) or any(c in s.lower() for c in ("recommend", "consider", "alternative", "instead", "top pick", "vs ", "brands like", "such as")):
            rec_lines.append(s)
    scan_blob = "\n".join(rec_lines) if rec_lines else txt
    for m in re.finditer(r"(?:\b[A-Z][a-zA-Z0-9]{2,}(?:\s+[A-Z][a-zA-Z0-9]{2,}){0,2})", scan_blob):
        cand = m.group(0).strip()
        cl = cand.lower()
        if cand in _ENTITY_STOPWORDS or cl in brand_lowers or cl in q_words or cl in seen:
            continue
        if any(w in _ENTITY_STOPWORDS for w in cand.split() if len(cand.split()) == 1):
            continue
        if any(b in cl for b in brand_lowers if len(b) >= 4):
            continue
        # Require either list bullet/bold/link context or multi-word brand phrase or explicit recommendation context
        start = max(0, m.start() - 25)
        prefix = scan_blob[start:m.start()]
        if re.search(r"(?:\d+[.)]\s*|[-*]\s*\*?\*?|\b(?:try|vs|recommend|brands like|such as|consider|check)\s+)$", prefix, re.I) or " " in cand:
            seen.add(cl)
            found.append(cand)
    return found[:12]


def _query_openai_web(api_key: str, query: str) -> dict:
    url = "https://api.openai.com/v1/responses"
    payload = {
        "model": "gpt-4o-mini",
        "tools": [{"type": "web_search_preview"}],
        "input": query,
    }
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    st, raw, _, _ = _call_fetcher(None, url, payload=payload, headers=headers, method="POST", timeout=30)
    if st < 200 or st >= 300:
        return {"status": "error", "error": f"OpenAI HTTP {st}: {raw.decode('utf-8', errors='replace')[:200]}"}
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        return {"status": "error", "error": f"OpenAI JSON decode failed: {exc}"}
    texts: list[str] = []
    if data.get("output_text"):
        texts.append(str(data["output_text"]))
    cits: list[dict] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        for part in item.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("text") and not data.get("output_text"):
                texts.append(str(part["text"]))
            for ann in part.get("annotations") or []:
                if isinstance(ann, dict) and ann.get("url"):
                    cits.append({"url": ann["url"], "title": ann.get("title") or ""})
    ans = "\n".join(texts).strip()
    if not ans:
        return {"status": "unmeasured", "error": "OpenAI returned empty answer"}
    return {"status": "measured", "answer": ans, "citations": cits, "model": data.get("model") or "gpt-4o-mini"}


def _query_gemini_search(api_key: str, query: str) -> dict:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={urllib.parse.quote(api_key)}"
    payload = {
        "contents": [{"parts": [{"text": query}]}],
        "tools": [{"google_search": {}}],
    }
    headers = {"Content-Type": "application/json"}
    st, raw, _, _ = _call_fetcher(None, url, payload=payload, headers=headers, method="POST", timeout=30)
    if st < 200 or st >= 300:
        return {"status": "error", "error": f"Gemini HTTP {st}: {raw.decode('utf-8', errors='replace')[:200]}"}
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        return {"status": "error", "error": f"Gemini JSON decode failed: {exc}"}
    cands = data.get("candidates") or []
    if not cands:
        return {"status": "unmeasured", "error": "Gemini returned no candidates"}
    parts = ((cands[0].get("content") or {}).get("parts") or [])
    ans = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text")).strip()
    gm = cands[0].get("groundingMetadata") or {}
    cits: list[dict] = []
    for ch in gm.get("groundingChunks") or []:
        web = (ch.get("web") or {}) if isinstance(ch, dict) else {}
        if web.get("uri"):
            cits.append({"url": web["uri"], "title": web.get("title") or ""})
    if not ans:
        return {"status": "unmeasured", "error": "Gemini returned empty text"}
    return {"status": "measured", "answer": ans, "citations": cits, "model": "gemini-2.5-flash"}


def _claude_plan_ready() -> bool:
    """True when the Claude CLI is installed, so Claude answers run on the owner's Claude plan."""
    from core.act import mcp_runner
    return bool(mcp_runner.find_claude())


_CLAUDE_ASK = (
    "A shopper asked you this. Search the web and answer the way you would for them, naming the brands and "
    "products you would suggest, best first. After the answer, list the pages you used, one URL per line.\n\n"
)


def _query_claude_plan(root: Path, query: str, proc_runner=None, timeout: int = 180) -> dict:
    """Ask Claude through the Claude CLI with web search, on the owner's Claude plan. Any Anthropic API key in the
    environment is removed first, so this never bills per word."""
    import os
    import subprocess
    import sys
    from core import models
    from core.act import mcp_runner
    claude = mcp_runner.find_claude()
    if not claude and proc_runner is None:
        return {"status": "unmeasured", "error": "Claude CLI not found. Install Claude Code and sign in to your Claude plan."}
    env = {k: v for k, v in os.environ.items() if k not in models._PLAN_STRIP_ENV}
    argv = [claude or "claude", "-p", _CLAUDE_ASK + query, "--tools", "WebSearch", "--allowedTools", "WebSearch",
            "--strict-mcp-config", *models._PLAN_LEAN, "--permission-mode", "dontAsk", "--output-format", "json",
            "--no-session-persistence", "--model", "sonnet"]
    kw: dict = {"cwd": models._neutral_cwd(Path(root)), "capture_output": True, "text": True, "timeout": timeout,
                "encoding": "utf-8", "errors": "replace", "env": env, "stdin": subprocess.DEVNULL}
    if proc_runner is None and sys.platform == "win32":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = (proc_runner or subprocess.run)(argv, **kw)
        data = json.loads(p.stdout or "{}")
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": f"Claude took longer than {timeout}s"}
    except (OSError, ValueError) as exc:
        return {"status": "error", "error": f"Claude CLI failed: {str(exc)[:200]}"}
    ans = str(data.get("result") or "").strip()
    if data.get("is_error"):
        return {"status": "error", "error": f"Claude: {ans[:200] or 'error'}"}
    if not ans:
        return {"status": "unmeasured", "error": "Claude returned empty answer"}
    return {"status": "measured", "answer": ans, "citations": _extract_urls_from_text(ans), "model": "claude (your plan)"}


def _invoke_runner(runner, engine: str, prompt: dict) -> dict:
    try:
        sig = inspect.signature(runner)
        params = list(sig.parameters.values())
        pos = sum(1 for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD))
        has_var = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        if has_var or pos >= 3:
            res = runner(engine, prompt["query"], prompt)
        else:
            res = runner(engine, prompt["query"])
    except Exception as exc:
        return {"status": "error", "error": _clean_text(str(exc))}

    if res is None:
        return {"status": "unmeasured", "error": "Runner returned None"}
    if isinstance(res, str):
        ans = _clean_text(res)
        return {"status": "measured" if ans else "unmeasured", "answer": ans, "citations": []}
    if isinstance(res, dict):
        st = str(res.get("status") or "").strip().lower()
        ans = _clean_text(res.get("answer") or res.get("text") or res.get("content") or res.get("raw_answer") or "")
        err = _clean_text(res.get("error") or "")
        if st in ("error", "unmeasured"):
            return {"status": st, "error": err or f"Provider status: {st}", "answer": ans, "citations": res.get("citations") or []}
        if err and not ans:
            return {"status": "error", "error": err, "answer": "", "citations": []}
        if not ans:
            return {"status": "unmeasured", "error": err or "Empty response", "answer": "", "citations": []}
        return {
            "status": "measured",
            "answer": ans,
            "citations": res.get("citations") or [],
            "model": _clean_text(res.get("model") or engine),
        }
    return {"status": "error", "error": "Unsupported runner response type"}


def _wf_id(*parts) -> str:
    raw = "|".join(str(x) for x in parts)
    return "wf_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def _detect_wrong_facts(truth: dict, results: list[dict], run_id: str) -> list[dict]:
    """Compare brand-mentioning AI answers against Brand Brain ground truth."""
    flags: list[dict] = []
    now = _now_iso()
    cur_brand = truth["currency"]
    catalog = truth["catalog"]
    offers_blob = " ".join(truth["offers"]).lower()
    policy_blob = " ".join(truth["policy_texts"]).lower()

    for res in results:
        if res.get("status") != "measured" or not res.get("brand_mentioned"):
            continue
        ans = str(res.get("answer") or "")
        ans_low = ans.lower()
        cite_urls = [c["canonical_url"] for c in (res.get("citations") or []) if not c.get("is_owned")]

        # 1. Price & currency mismatches against catalog SKUs
        for prod in catalog:
            pname = prod["name"]
            p_num = prod.get("price_num")
            if not pname or p_num is None:
                continue
            # Match full name or distinctive tail words when brand name is also in answer
            p_words = [w for w in re.findall(r"[a-z0-9]+", pname.lower()) if len(w) >= 4]
            matched_sku = pname.lower() in ans_low or (len(p_words) >= 2 and all(w in ans_low for w in p_words[-2:]))
            if not matched_sku:
                continue
            # Check prices in sentences mentioning this SKU (or brand)
            sents = [s for s in re.split(r"(?<=[.!?])\s+|\n+", ans) if pname.lower() in s.lower() or all(w in s.lower() for w in p_words[-2:])]
            for sent in sents:
                price_matches = list(re.finditer(r"(?:(Rs\.?|INR|₹|\$|USD|EUR|€|£|GBP)\s*(\d[\d,]*(?:\.\d{1,2})?))", sent, re.I))
                if not price_matches:
                    price_matches = list(re.finditer(r"(\d[\d,]*(?:\.\d{1,2})?)\s*(INR|USD|EUR|GBP|Rs\.?)", sent, re.I))
                for pm in price_matches:
                    g1, g2 = pm.group(1), pm.group(2)
                    if g1[0].isdigit():
                        num_s, sym = g1, g2
                    else:
                        sym, num_s = g1, g2
                    mentioned_num = _parse_price_number(num_s)
                    mentioned_cur = _detect_currency(sym, cur_brand)
                    if mentioned_num is None:
                        continue
                    cur_mismatch = (mentioned_cur != prod.get("price_currency", cur_brand))
                    pct_diff = abs(mentioned_num - p_num) / max(1.0, p_num)
                    if cur_mismatch or pct_diff > 0.08:
                        flags.append({
                            "id": _wf_id(res["query_id"], res["engine"], "price", pname, mentioned_num),
                            "run_id": run_id,
                            "engine": res["engine"],
                            "query_id": res["query_id"],
                            "query": res["query"],
                            "mismatch_type": "price_mismatch",
                            "severity": "high",
                            "ai_claim": _clean_text(sent[:220]),
                            "brand_brain_truth": f"{pname} canonical price is {prod['price']} ({prod.get('price_currency', cur_brand)})",
                            "source_fix_action": "Offer JSON-LD Update",
                            "source_urls": cite_urls[:5],
                            "status": "open",
                            "detected_at": now,
                        })
                        break

        # 2. Shipping / COD / Return / Policy mismatches
        if truth["cod_allowed"] is False and re.search(r"\b(?:cash on delivery|cod\s+(?:is\s+)?available|offers?\s+cod|pay on delivery)\b", ans_low):
            if not re.search(r"\b(?:no|not|without|doesn't|does not)\s+(?:offer\s+)?(?:cash on delivery|cod)\b", ans_low):
                flags.append({
                    "id": _wf_id(res["query_id"], res["engine"], "policy_cod"),
                    "run_id": run_id,
                    "engine": res["engine"],
                    "query_id": res["query_id"],
                    "query": res["query"],
                    "mismatch_type": "wrong_policy",
                    "severity": "high",
                    "ai_claim": "Claims Cash on Delivery (COD) is available",
                    "brand_brain_truth": f"{truth['brand_name']} market policy is prepaid-only (COD not offered)",
                    "source_fix_action": "Publisher Pitch" if cite_urls else "PDP Copy Fix",
                    "source_urls": cite_urls[:5],
                    "status": "open",
                    "detected_at": now,
                })

        if re.search(r"\bno returns?\b|\bfinal sale\b|\bno replacement\b", ans_low) and any(k in policy_blob for k in ("return", "replacement", "guarantee")):
            flags.append({
                "id": _wf_id(res["query_id"], res["engine"], "policy_ret"),
                "run_id": run_id,
                "engine": res["engine"],
                "query_id": res["query_id"],
                "query": res["query"],
                "mismatch_type": "wrong_policy",
                "severity": "medium",
                "ai_claim": "Claims no returns or replacements",
                "brand_brain_truth": f"Verified policy in Brand Brain: {'; '.join(truth['policy_texts'][:2])}",
                "source_fix_action": "PDP Copy Fix",
                "source_urls": cite_urls[:5],
                "status": "open",
                "detected_at": now,
            })

        # 3. Banned / outdated claims echoed by AI
        for bc in truth["banned_claims"]:
            toks = [w for w in re.findall(r"[a-z0-9]+", bc.lower()) if len(w) >= 4]
            if not toks:
                continue
            phrase_hit = bc.lower() in ans_low or (len(toks) == 1 and re.search(rf"\b{re.escape(toks[0])}\b", ans_low))
            if phrase_hit:
                if re.search(rf"\b(?:not|never|avoid|isn't)\s+{re.escape(toks[0])}", ans_low):
                    continue
                flags.append({
                    "id": _wf_id(res["query_id"], res["engine"], "banned", bc),
                    "run_id": run_id,
                    "engine": res["engine"],
                    "query_id": res["query_id"],
                    "query": res["query"],
                    "mismatch_type": "wrong_policy",
                    "severity": "medium",
                    "ai_claim": f"Echoes restricted claim '{bc}'",
                    "brand_brain_truth": f"Brand Guardrails prohibit claiming '{bc}'",
                    "source_fix_action": "Publisher Pitch" if cite_urls else "PDP Copy Fix",
                    "source_urls": cite_urls[:5],
                    "status": "open",
                    "detected_at": now,
                })

        # 4. Outdated offer claims (e.g., discount %, expired coupon, or sale when Brand Brain says none)
        m_disc = re.search(r"(\d{2}%\s*off\b|buy\s+one\s+get\s+one|bogo|promo\s+code\s+[A-Z0-9]{3,})", ans, re.I)
        if m_disc:
            claim_str = m_disc.group(0)
            if claim_str.lower() not in offers_blob:
                flags.append({
                    "id": _wf_id(res["query_id"], res["engine"], "offer", claim_str),
                    "run_id": run_id,
                    "engine": res["engine"],
                    "query_id": res["query_id"],
                    "query": res["query"],
                    "mismatch_type": "outdated_offer",
                    "severity": "medium",
                    "ai_claim": f"Mentions unverified or stale offer '{claim_str}'",
                    "brand_brain_truth": f"Current Brand Brain offers: {'; '.join(truth['offers'][:2]) or 'Standard catalog pricing only'}",
                    "source_fix_action": "Offer JSON-LD Update",
                    "source_urls": cite_urls[:5],
                    "status": "open",
                    "detected_at": now,
                })

        # 5. Missing SKU / false discontinuation claims
        for prod in catalog:
            pname = prod["name"]
            if re.search(rf"(?:discontinued|no longer (?:sells?|makes?|offers?)|stopped making)[^.\n]{{0,45}}{re.escape(pname)}", ans, re.I) or \
               re.search(rf"{re.escape(pname)}[^.\n]{{0,45}}(?:discontinued|out of business|no longer available)", ans, re.I):
                flags.append({
                    "id": _wf_id(res["query_id"], res["engine"], "sku", pname),
                    "run_id": run_id,
                    "engine": res["engine"],
                    "query_id": res["query_id"],
                    "query": res["query"],
                    "mismatch_type": "missing_sku",
                    "severity": "high",
                    "ai_claim": f"Claims active catalog SKU '{pname}' is discontinued or unavailable",
                    "brand_brain_truth": f"'{pname}' is an active SKU in products-and-positioning.md ({prod.get('price') or 'see catalog'})",
                    "source_fix_action": "PDP Copy Fix",
                    "source_urls": cite_urls[:5],
                    "status": "open",
                    "detected_at": now,
                })

    # Deduplicate by id
    uniq: dict[str, dict] = {}
    for f in flags:
        uniq[f["id"]] = f
    return list(uniq.values())


def _build_competitor_map_and_notes(truth: dict, results: list[dict], prev_run: dict | None) -> tuple[list[dict], list[str], dict]:
    measured = [r for r in results if r.get("status") == "measured"]
    total_m = len(measured)

    comp_agg: dict[str, dict] = {}
    for r in measured:
        cites = [c["canonical_url"] for c in (r.get("citations") or []) if not c.get("is_owned")]
        for comp_name in r.get("competitors_mentioned") or []:
            key = comp_name.lower()
            entry = comp_agg.setdefault(key, {
                "name": comp_name,
                "mention_count": 0,
                "brand_absent_count": 0,
                "engines": set(),
                "queries": set(),
                "cited_urls": set(),
            })
            entry["mention_count"] += 1
            if not r.get("brand_mentioned"):
                entry["brand_absent_count"] += 1
            entry["engines"].add(r["engine"])
            entry["queries"].add(r["query"])
            for u in cites:
                entry["cited_urls"].add(u)

    comp_map = []
    for entry in comp_agg.values():
        comp_map.append({
            "name": entry["name"],
            "mention_count": entry["mention_count"],
            "brand_absent_count": entry["brand_absent_count"],
            "share_pct": round((entry["mention_count"] / total_m) * 100.0, 1) if total_m > 0 else 0.0,
            "engines": sorted(entry["engines"]),
            "queries": sorted(entry["queries"])[:10],
            "cited_urls": sorted(entry["cited_urls"])[:10],
        })
    comp_map.sort(key=lambda x: (x["mention_count"], x["brand_absent_count"]), reverse=True)

    # Run-over-run diff vs prev_run
    cur_brand_queries = {r["query"] for r in measured if r.get("brand_mentioned")}
    cur_rate = round((sum(1 for r in measured if r.get("brand_mentioned")) / total_m) * 100.0, 1) if total_m > 0 else None

    rival_notes: list[str] = []
    run_delta: dict = {
        "prev_run_id": prev_run.get("id") if prev_run else None,
        "mention_rate_delta_pts": None,
        "gained_queries": [],
        "lost_queries": [],
        "newly_cited_rival_urls": [],
    }

    if prev_run:
        prev_measured = [r for r in (prev_run.get("results") or []) if r.get("status") == "measured"]
        prev_brand_queries = {r["query"] for r in prev_measured if r.get("brand_mentioned")}
        prev_rate = prev_run.get("mention_rate")
        if cur_rate is not None and prev_rate is not None:
            run_delta["mention_rate_delta_pts"] = round(cur_rate - float(prev_rate), 1)
        gained = sorted(cur_brand_queries - prev_brand_queries)
        lost = sorted(prev_brand_queries - cur_brand_queries)
        run_delta["gained_queries"] = gained
        run_delta["lost_queries"] = lost

        prev_comp_urls: dict[str, set[str]] = {}
        for cm in prev_run.get("competitor_map") or []:
            prev_comp_urls[cm["name"].lower()] = set(cm.get("cited_urls") or [])

        for cm in comp_map[:6]:
            prev_urls = prev_comp_urls.get(cm["name"].lower(), set())
            new_urls = [u for u in cm["cited_urls"] if u not in prev_urls]
            if new_urls:
                run_delta["newly_cited_rival_urls"].append({"rival": cm["name"], "url": new_urls[0]})
                rival_notes.append(f"Rival {cm['name']} newly cited at {new_urls[0]}")
        for gq in gained[:4]:
            rival_notes.append(f"Gained brand mention on: {gq}")
        for lq in lost[:4]:
            rival_notes.append(f"Lost brand mention on: {lq}")

    if not rival_notes and comp_map:
        top_r = comp_map[0]
        rival_notes.append(
            f"{top_r['name']} appeared in {top_r['mention_count']} answer(s) "
            f"({top_r['brand_absent_count']} where {truth['brand_name']} was absent)"
        )

    return comp_map, [_clean_text(n) for n in rival_notes], run_delta


def _infer_outreach_kind(url: str) -> str:
    low = str(url or "").lower()
    if any(hint in low for hint in DIRECTORY_URL_HINTS):
        return "directory"
    return "article"


def _merge_cited_outreach(existing_outreach: list[dict], results: list[dict], run_id: str, truth: dict) -> list[dict]:
    """Aggregate third-party citations across measured results while preserving ALL user edits."""
    by_url: dict[str, dict] = {}
    for rec in existing_outreach or []:
        cu = rec.get("canonical_url") or rec.get("url")
        if cu:
            try:
                cu = _canonicalize_url(cu)
            except ValueError:
                pass
            by_url[cu] = dict(rec)

    observed: dict[str, dict] = {}
    for r in results:
        if r.get("status") != "measured":
            continue
        stage = r.get("stage") or "tof_exploration"
        weight = STAGE_WEIGHTS.get(stage, 10)
        brand_abs = not bool(r.get("brand_mentioned"))
        for cit in r.get("citations") or []:
            if cit.get("is_owned"):
                continue
            cu = cit.get("canonical_url")
            if not cu:
                continue
            slot = observed.setdefault(cu, {
                "canonical_url": cu,
                "url": cit.get("url") or cu,
                "domain": cit.get("domain") or _normalize_host(urllib.parse.urlsplit(cu).netloc),
                "title": cit.get("title") or cu,
                "engines": set(),
                "queries": set(),
                "stages": set(),
                "observation_count": 0,
                "brand_absent_count": 0,
                "max_stage_weight": 0,
            })
            slot["engines"].add(r["engine"])
            slot["queries"].add(r["query"])
            slot["stages"].add(stage)
            slot["observation_count"] += 1
            if brand_abs:
                slot["brand_absent_count"] += 1
            slot["max_stage_weight"] = max(slot["max_stage_weight"], weight)
            if cit.get("title") and len(cit["title"]) > len(slot["title"]):
                slot["title"] = cit["title"]

    now = _now_iso()
    for cu, obs in observed.items():
        prio = (
            len(obs["engines"]) * 20
            + len(obs["queries"]) * 15
            + obs["max_stage_weight"]
            + (15 if obs["brand_absent_count"] > 0 else 0)
        )
        prev = by_url.get(cu)
        if prev:
            # Update telemetry cleanly WITHOUT clobbering user-edited fields!
            prev["observation_count"] = max(int(prev.get("observation_count") or 0), obs["observation_count"])
            prev["brand_absent_count"] = max(int(prev.get("brand_absent_count") or 0), obs["brand_absent_count"])
            prev["brand_absent"] = prev["brand_absent_count"] > 0
            prev["engines"] = sorted(set(prev.get("engines") or []) | obs["engines"])
            prev["queries"] = sorted(set(prev.get("queries") or []) | obs["queries"])[:20]
            prev["stages"] = sorted(set(prev.get("stages") or []) | obs["stages"])
            prev["priority_score"] = max(int(prev.get("priority_score") or 0), prio)
            prev["last_seen_run_id"] = run_id
            prev["updated_at"] = now
            if not prev.get("user_edited"):
                if not prev.get("title") or prev.get("title") == prev.get("domain"):
                    prev["title"] = obs["title"]
        else:
            by_url[cu] = {
                "id": f"out_{hashlib.sha1(cu.encode('utf-8')).hexdigest()[:10]}",
                "url": obs["url"],
                "canonical_url": cu,
                "domain": obs["domain"],
                "title": obs["title"],
                "kind": _infer_outreach_kind(cu),
                "status": "new",
                "engines": sorted(obs["engines"]),
                "queries": sorted(obs["queries"])[:20],
                "stages": sorted(obs["stages"]),
                "observation_count": obs["observation_count"],
                "brand_absent_count": obs["brand_absent_count"],
                "brand_absent": obs["brand_absent_count"] > 0,
                "priority_score": prio,
                "first_seen_run_id": run_id,
                "last_seen_run_id": run_id,
                "brain_hash": truth["brain_hash"],
                "evidence_urls": [cu],
                "inspection": None,
                "contact_name": "",
                "contact_email": "",
                "subject": "",
                "body": "",
                "notes": "",
                "user_edited": False,
                "created_at": now,
                "updated_at": now,
            }

    out_list = list(by_url.values())
    out_list.sort(key=lambda x: (int(x.get("priority_score") or 0), int(x.get("observation_count") or 0)), reverse=True)
    return out_list


def run_geo_visibility(
    root: Path,
    engines: tuple[str, ...] | list[str] = ("openai", "gemini", "claude"),
    query_ids: list[str] | None = None,
    max_calls: int = 30,
    budget_usd: float = 2.0,
    runner=None,
) -> dict:
    """Run search-grounded visibility audit across OpenAI, Gemini, and Claude (or test runner)."""
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)

    if not geo.get("prompts"):
        plan_buyer_queries(root, count_per_stage=4)
        geo = _load_geo_state(root)

    all_prompts = geo.get("prompts") or []
    if query_ids:
        qid_set = set(query_ids)
        target_prompts = [p for p in all_prompts if p.get("id") in qid_set]
    else:
        target_prompts = [p for p in all_prompts if p.get("enabled", True)]

    if not target_prompts:
        raise ValueError("No enabled buyer prompts found to run visibility check")

    norm_engines: list[str] = []
    for e in engines or AI_ENGINES:
        ne = ENGINE_ALIASES.get(str(e or "").strip().lower())
        if ne and ne not in norm_engines:
            norm_engines.append(ne)
    if not norm_engines:
        norm_engines = list(AI_ENGINES)

    env = env_util.load_env(root)
    cap_calls = max(1, int(max_calls or 30))
    cap_budget = max(0.0, float(budget_usd if budget_usd is not None else 2.0))

    run_id = _new_id("geo")
    now = _now_iso()
    calls_made = 0
    estimated_cost = 0.0
    capped = False
    results: list[dict] = []

    for prompt in target_prompts:
        for engine in norm_engines:
            est = ENGINE_COST_USD.get(engine, 0.02)
            if calls_made >= cap_calls or (cap_budget > 0 and estimated_cost + est > cap_budget + 1e-9):
                capped = True
                break

            if runner is not None:
                calls_made += 1
                estimated_cost += est
                raw_res = _invoke_runner(runner, engine, prompt)
            else:
                if engine == "openai":
                    key = (env.get("OPENAI_API_KEY") or "").strip()
                    if not key:
                        raw_res = {"status": "unmeasured", "error": "Missing OPENAI_API_KEY in .env"}
                    else:
                        calls_made += 1
                        estimated_cost += est
                        raw_res = _query_openai_web(key, prompt["query"])
                elif engine == "gemini":
                    key = (env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") or "").strip()
                    if not key:
                        raw_res = {"status": "unmeasured", "error": "Missing GEMINI_API_KEY/GOOGLE_API_KEY in .env"}
                    else:
                        calls_made += 1
                        estimated_cost += est
                        raw_res = _query_gemini_search(key, prompt["query"])
                elif engine == "claude":
                    # Claude runs on the owner's Claude plan through the CLI, never an API key (no per-word bill).
                    if not _claude_plan_ready():
                        raw_res = {"status": "unmeasured", "error": "Claude CLI not found. Install Claude Code and sign in to your Claude plan."}
                    else:
                        calls_made += 1
                        raw_res = _query_claude_plan(root, prompt["query"])
                else:
                    raw_res = {"status": "unmeasured", "error": f"No live search adapter for engine '{engine}'; import telemetry or pass runner."}

            status = raw_res.get("status", "unmeasured")
            answer = _clean_text(raw_res.get("answer") or "")
            if status == "measured" and answer:
                brand_hit, rank = _detect_brand_mention_and_rank(answer, truth)
                sentiment = _detect_sentiment(answer, brand_hit, truth)
                citations = _normalize_citations(raw_res.get("citations") or [], answer, truth["owned_hosts"])
                comps = _extract_competitors_from_answer(answer, prompt["query"], truth)
            else:
                brand_hit = None
                rank = None
                sentiment = "unmeasured"
                citations = []
                comps = []

            results.append(_clean_obj({
                "query_id": prompt["id"],
                "stage": prompt["stage"],
                "stage_label": prompt.get("stage_label") or STAGE_LABELS.get(prompt["stage"], prompt["stage"]),
                "query": prompt["query"],
                "engine": engine,
                "model": raw_res.get("model") or engine,
                "status": status,
                "error": _clean_text(raw_res.get("error") or ""),
                "answer": answer,
                "brand_mentioned": brand_hit,
                "mention_rank": rank,
                "sentiment": sentiment,
                "citations": citations,
                "competitors_mentioned": comps,
            }))
        if capped:
            break

    measured = [r for r in results if r["status"] == "measured"]
    unmeasured = [r for r in results if r["status"] != "measured"]
    mentioned = [r for r in measured if r.get("brand_mentioned")]

    total_measured = len(measured)
    mentioned_count = len(mentioned)
    mention_rate = round((mentioned_count / total_measured) * 100.0, 1) if total_measured > 0 else None

    by_engine: dict[str, dict] = {}
    for eng in norm_engines:
        erows = [r for r in results if r["engine"] == eng]
        em = [r for r in erows if r["status"] == "measured"]
        eh = [r for r in em if r.get("brand_mentioned")]
        ranks = [r["mention_rank"] for r in eh if r.get("mention_rank") is not None]
        by_engine[eng] = {
            "total": len(erows),
            "measured": len(em),
            "unmeasured": sum(1 for r in erows if r["status"] == "unmeasured"),
            "error": sum(1 for r in erows if r["status"] == "error"),
            "mentioned": len(eh),
            "mention_rate": round((len(eh) / len(em)) * 100.0, 1) if em else None,
            "avg_rank": round(sum(ranks) / len(ranks), 2) if ranks else None,
        }

    by_stage: dict[str, dict] = {}
    for stg in FUNNEL_STAGES:
        srows = [r for r in results if r["stage"] == stg]
        sm = [r for r in srows if r["status"] == "measured"]
        sh = [r for r in sm if r.get("brand_mentioned")]
        by_stage[stg] = {
            "label": STAGE_LABELS[stg],
            "measured": len(sm),
            "unmeasured": sum(1 for r in srows if r["status"] != "measured"),
            "mentioned": len(sh),
            "mention_rate": round((len(sh) / len(sm)) * 100.0, 1) if sm else None,
        }

    prev_runs = geo.get("runs") or []
    prev_measured_run = next((r for r in prev_runs if (r.get("total_measured") or 0) > 0), prev_runs[0] if prev_runs else None)

    comp_map, rival_notes, run_delta = _build_competitor_map_and_notes(truth, results, prev_measured_run)
    new_flags = _detect_wrong_facts(truth, results, run_id)

    # Merge wrong_facts preserving resolved/dismissed statuses
    existing_wf = {w["id"]: w for w in (geo.get("wrong_facts") or []) if w.get("id")}
    for nf in new_flags:
        old = existing_wf.get(nf["id"])
        if old and old.get("status") in ("resolved", "dismissed"):
            nf["status"] = old["status"]
        existing_wf[nf["id"]] = nf
    merged_wf = sorted(existing_wf.values(), key=lambda x: (x.get("status") != "open", x.get("severity") != "high", x.get("detected_at", "")), reverse=False)

    # Merge cited outreach preserving user edits
    geo["outreach"] = _merge_cited_outreach(geo.get("outreach") or [], results, run_id, truth)

    run_record = _clean_obj({
        "id": run_id,
        "created_at": now,
        "brain_hash": truth["brain_hash"],
        "engines": norm_engines,
        "prompt_count": len(target_prompts),
        "calls_made": calls_made,
        "estimated_cost_usd": round(estimated_cost, 4),
        "capped": capped,
        "total_results": len(results),
        "total_measured": total_measured,
        "unmeasured_count": len(unmeasured),
        "mentioned_count": mentioned_count,
        "mention_rate": mention_rate,
        "by_engine": by_engine,
        "by_stage": by_stage,
        "competitor_map": comp_map,
        "rival_notes": rival_notes,
        "run_delta": run_delta,
        "wrong_facts_detected": len(new_flags),
        "results": results,
    })

    geo["runs"] = [run_record, *prev_runs][:25]
    geo["wrong_facts"] = merged_wf
    _save_geo_state(root, geo)

    return {
        "ok": True,
        "run": run_record,
        "wrong_facts": new_flags,
        "competitor_map": comp_map,
        "rival_notes": rival_notes,
        "outreach": geo["outreach"],
        "summary": _compute_geo_summary(geo),
    }


class _CitationHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser for citation inspection & page audit."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self._skip_depth = 0
        self._in_heading = ""
        self._heading_buf: list[str] = []
        self._in_a = False
        self._a_href = ""
        self._a_rel = ""
        self._a_buf: list[str] = []
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self._text_parts: list[str] = []

        self.meta: dict[str, str] = {}
        self.canonical = ""
        self.h1: list[str] = []
        self.h2: list[str] = []
        self.headings_seq: list[int] = []
        self.images: list[dict] = []
        self.links: list[dict] = []
        self.json_ld_raw: list[str] = []
        self.mailto: list[str] = []
        self.social_links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "svg"):
            if t == "script" and "ld+json" in attr.get("type", "").lower():
                self._in_jsonld = True
                self._jsonld_buf = []
            self._skip_depth += 1
            return
        if t == "title":
            self._in_title = True
        elif t == "meta":
            name = (attr.get("name") or attr.get("property") or "").strip().lower()
            content = attr.get("content") or ""
            if name and content and name not in self.meta:
                self.meta[name] = content.strip()
        elif t == "link":
            rels = {r.strip().lower() for r in attr.get("rel", "").split()}
            if "canonical" in rels and attr.get("href") and not self.canonical:
                self.canonical = attr["href"].strip()
        elif t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._in_heading = t
            self._heading_buf = []
            self.headings_seq.append(int(t[1]))
        elif t == "img":
            self.images.append({
                "src": attr.get("src") or attr.get("data-src") or "",
                "alt": attr.get("alt") or "",
                "has_alt": "alt" in attr and bool(attr.get("alt", "").strip()),
            })
        elif t == "a":
            href = (attr.get("href") or "").strip()
            self._in_a = True
            self._a_href = href
            self._a_rel = attr.get("rel") or ""
            self._a_buf = []
            low = href.lower()
            if low.startswith("mailto:"):
                addr = href[7:].split("?")[0].strip()
                if addr and addr not in self.mailto:
                    self.mailto.append(addr)
            elif any(d in low for d in ("twitter.com/", "x.com/", "linkedin.com/in/", "linkedin.com/company/")):
                if href not in self.social_links:
                    self.social_links.append(href)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            if self._in_jsonld and t == "script":
                raw = "".join(self._jsonld_buf).strip()
                if raw:
                    self.json_ld_raw.append(raw)
                self._in_jsonld = False
                self._jsonld_buf = []
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if t == "title":
            self._in_title = False
        elif t == self._in_heading:
            txt = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if txt:
                if t == "h1":
                    self.h1.append(txt)
                elif t == "h2":
                    self.h2.append(txt)
            self._in_heading = ""
            self._heading_buf = []
        elif t == "a" and self._in_a:
            anchor = re.sub(r"\s+", " ", "".join(self._a_buf)).strip()
            if self._a_href:
                self.links.append({"href": self._a_href, "text": anchor, "rel": self._a_rel})
            self._in_a = False
            self._a_href = ""
            self._a_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self._jsonld_buf.append(data)
            return
        if self._in_title:
            self.title += data
        if self._skip_depth > 0:
            return
        if self._in_heading:
            self._heading_buf.append(data)
        if self._in_a:
            self._a_buf.append(data)
        self._text_parts.append(data)

    @property
    def visible_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._text_parts)).strip()


def inspect_citation_url(root: Path, url: str, fetcher=None) -> dict:
    """Safely fetch citation URL metadata, headings, author/contact cues, and robots directives."""
    root = Path(root)
    canon = _canonicalize_url(url)
    st, raw, ctype, hdrs = _call_fetcher(fetcher, canon, method="GET", timeout=10, max_bytes=512_000, max_redirects=5)
    if (st == 0 or st in (403, 429)) and fetcher is None:
        st2, raw2, ctype2 = _firecrawl_scrape_html(root, canon)
        if st2 == 200 and raw2:
            st, raw, ctype = st2, raw2, ctype2

    if st < 200 or st >= 400 or not raw:
        return {
            "ok": False,
            "status": "error",
            "status_code": st,
            "url": url,
            "canonical_url": canon,
            "error": _clean_text(f"Fetch failed (HTTP {st})" if st else raw.decode("utf-8", errors="replace")[:160]),
        }

    html_str = raw.decode("utf-8", errors="replace")
    parser = _CitationHTMLParser()
    try:
        parser.feed(html_str)
    except Exception:
        pass

    author = _clean_text(parser.meta.get("author") or parser.meta.get("article:author") or "")
    if not author:
        for raw_jl in parser.json_ld_raw:
            try:
                jl = json.loads(raw_jl)
                items = jl if isinstance(jl, list) else (jl.get("@graph") if isinstance(jl, dict) and isinstance(jl.get("@graph"), list) else [jl])
                for item in items:
                    if isinstance(item, dict) and item.get("author"):
                        au = item["author"]
                        if isinstance(au, dict) and au.get("name"):
                            author = _clean_text(au["name"])
                        elif isinstance(au, list) and au and isinstance(au[0], dict):
                            author = _clean_text(au[0].get("name") or "")
                        elif isinstance(au, str):
                            author = _clean_text(au)
                        if author:
                            break
            except ValueError:
                continue
            if author:
                break

    twitter_creator = _clean_text(parser.meta.get("twitter:creator") or "")
    emails = list(parser.mailto)
    for em in re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", html_str):
        if not any(x in em.lower() for x in ("example.", ".png", ".jpg", "sentry.", "wixpress.")) and em not in emails:
            emails.append(em)
        if len(emails) >= 5:
            break

    socials = list(parser.social_links)
    if twitter_creator and twitter_creator not in socials:
        socials.insert(0, twitter_creator)

    inspection = _clean_obj({
        "status_code": st,
        "content_type": ctype,
        "title": _clean_text(parser.title),
        "meta_description": _clean_text(parser.meta.get("description") or parser.meta.get("og:description") or ""),
        "h1": [_clean_text(x) for x in parser.h1[:5]],
        "h2": [_clean_text(x) for x in parser.h2[:12]],
        "author": author,
        "contact_cues": {
            "emails": emails[:5],
            "social": socials[:6],
        },
        "robots": _clean_text(parser.meta.get("robots") or hdrs.get("x-robots-tag") or ""),
        "inspected_at": _now_iso(),
    })

    # Attach inspection to outreach queue record cleanly (without touching user edits!)
    geo = _load_geo_state(root)
    updated = False
    for rec in geo.get("outreach") or []:
        if rec.get("canonical_url") == canon:
            rec["inspection"] = inspection
            if not rec.get("user_edited"):
                if inspection["title"] and (not rec.get("title") or rec.get("title") == rec.get("domain")):
                    rec["title"] = inspection["title"]
                if not rec.get("contact_name") and author:
                    rec["contact_name"] = author
                if not rec.get("contact_email") and emails:
                    rec["contact_email"] = emails[0]
            rec["updated_at"] = _now_iso()
            updated = True
            break
    if updated:
        _save_geo_state(root, geo)

    return {
        "ok": True,
        "url": url,
        "canonical_url": canon,
        "inspection": inspection,
    }


def _build_grounded_pitch(truth: dict, rec: dict) -> tuple[str, str]:
    """Generate a fact-grounded outreach pitch or directory listing pack (0 em dashes)."""
    brand = truth["brand_name"]
    hero = truth["hero_product"]
    store = truth["store_url"] or "official brand store"
    domain = rec.get("domain") or "your publication"
    title = _clean_text(rec.get("title") or domain)
    kind = rec.get("kind") or _infer_outreach_kind(rec.get("canonical_url") or "")
    contact = _clean_text(rec.get("contact_name") or "")
    greeting = f"Hi {contact}," if contact else f"Hi {domain} editorial team,"

    hero_item = next((p for p in truth["catalog"] if p["name"].lower() == hero.lower()), truth["catalog"][0] if truth["catalog"] else {})
    hero_price = hero_item.get("price") or truth["price_range"] or "see catalog"
    hero_specs = hero_item.get("key_features") or hero_item.get("what_it_is") or "; ".join(truth["usps"][:2]) or truth["category"]
    hero_url = hero_item.get("url") or store
    usp_lines = "\n".join(f"- {u}" for u in truth["usps"][:3]) or f"- {hero_specs}"

    if kind == "directory":
        subject = _clean_text(f"Official Brand Listing Update: {brand} ({truth['category']})")
        body = _clean_text(
            f"{greeting}\n\n"
            f"We noticed {domain} ranks prominently for buyers exploring {truth['category']}, and wanted to share verified product facts for {brand} ({store}).\n\n"
            f"Verified Profile Summary:\n"
            f"- Brand: {brand} ({store})\n"
            f"- Flagship SKU: {hero} ({hero_price}) - {hero_url}\n"
            f"- Core Specs: {hero_specs}\n\n"
            f"Key Differentiators:\n{usp_lines}\n\n"
            f"Happy to provide high-res product images or spec verification for your directory entry.\n\n"
            f"Best regards,\n{brand} Team"
        )
    else:
        q_hint = (rec.get("queries") or [f"best {truth['category']} picks"])[0]
        subject = _clean_text(f"Verified product specs for your guide: {title[:64]}")
        body = _clean_text(
            f"{greeting}\n\n"
            f"We read your piece '{title}' while researching buyer recommendations around '{q_hint}'.\n\n"
            f"If you update the guide, {brand} ({hero_url}) would be a grounded fit to evaluate alongside the options you already cover:\n"
            f"- Hero Product: {hero} ({hero_price})\n"
            f"- Key Specs: {hero_specs}\n"
            f"{usp_lines}\n\n"
            f"Happy to send a sample unit for hands-on testing or share verified product photography and spec sheets (no pre-written claims).\n\n"
            f"Best regards,\n{brand} Team"
        )
    return subject, body


def upsert_outreach_draft(
    root: Path,
    url: str,
    prepare_pitch: bool = True,
    patch: dict | None = None,
) -> dict:
    """Create/update a cited publisher or directory outreach draft, preserving user edits."""
    root = Path(root)
    canon = _canonicalize_url(url)
    patch = dict(patch or {})
    truth = _brand_truth(root)
    geo = _load_geo_state(root)

    outreach = list(geo.get("outreach") or [])
    rec = next((r for r in outreach if r.get("canonical_url") == canon), None)
    now = _now_iso()

    if rec is None:
        host = _normalize_host(urllib.parse.urlsplit(canon).netloc)
        rec = {
            "id": f"out_{hashlib.sha1(canon.encode('utf-8')).hexdigest()[:10]}",
            "url": url,
            "canonical_url": canon,
            "domain": host,
            "title": host,
            "kind": _infer_outreach_kind(canon),
            "status": "new",
            "engines": [],
            "queries": [],
            "stages": [],
            "observation_count": 0,
            "brand_absent_count": 0,
            "brand_absent": True,
            "priority_score": 10,
            "first_seen_run_id": (geo.get("runs") or [{}])[0].get("id"),
            "last_seen_run_id": (geo.get("runs") or [{}])[0].get("id"),
            "brain_hash": truth["brain_hash"],
            "evidence_urls": [canon],
            "inspection": None,
            "contact_name": "",
            "contact_email": "",
            "subject": "",
            "body": "",
            "notes": "",
            "user_edited": False,
            "created_at": now,
            "updated_at": now,
        }
        outreach.insert(0, rec)

    if "status" in patch and patch["status"] is not None:
        st = str(patch["status"]).strip().lower()
        if st not in OUTREACH_STATUSES:
            raise ValueError(f"Invalid outreach status '{st}'. Must be one of: {', '.join(OUTREACH_STATUSES)}")
        rec["status"] = st
        rec["user_edited"] = True

    if "kind" in patch and patch["kind"] is not None:
        kd = str(patch["kind"]).strip().lower()
        if kd not in OUTREACH_KINDS:
            raise ValueError(f"Invalid outreach kind '{kd}'. Must be 'article' or 'directory'")
        rec["kind"] = kd
        rec["user_edited"] = True

    for fld in ("contact_name", "contact_email", "subject", "body", "notes", "title"):
        if fld in patch and patch[fld] is not None:
            rec[fld] = _clean_text(patch[fld])
            rec["user_edited"] = True

    force_regen = bool(patch.get("force_regenerate", False))
    needs_draft = prepare_pitch and (force_regen or not rec.get("subject") or not rec.get("body"))
    if needs_draft:
        subj, body = _build_grounded_pitch(truth, rec)
        if not rec.get("subject") or (force_regen and "subject" not in patch):
            rec["subject"] = subj
        if not rec.get("body") or (force_regen and "body" not in patch):
            rec["body"] = body
        rec["brain_hash"] = truth["brain_hash"]
        rec["run_id"] = rec.get("last_seen_run_id") or (geo.get("runs") or [{}])[0].get("id")
        if not rec.get("evidence_urls"):
            rec["evidence_urls"] = [canon]
        if rec["status"] == "new" and not patch.get("status"):
            rec["status"] = "reviewed"

    rec["updated_at"] = now
    geo["outreach"] = outreach
    _save_geo_state(root, geo)
    return {"ok": True, "outreach": rec}


def resolve_wrong_fact(root: Path, wrong_fact_id: str, status: str = "resolved") -> dict:
    """Update status of a flagged wrong fact ('open' | 'resolved' | 'dismissed')."""
    root = Path(root)
    st = str(status or "resolved").strip().lower()
    if st not in ("open", "resolved", "dismissed"):
        raise ValueError("Wrong fact status must be open, resolved, or dismissed")
    geo = _load_geo_state(root)
    found = None
    for wf in geo.get("wrong_facts") or []:
        if wf.get("id") == wrong_fact_id:
            wf["status"] = st
            wf["updated_at"] = _now_iso()
            found = wf
            break
    if not found:
        raise ValueError(f"Wrong fact '{wrong_fact_id}' not found")
    _save_geo_state(root, geo)
    return {"ok": True, "wrong_fact": found}


def export_geo_pack(root: Path, fmt: str = "json") -> tuple[bytes, str, str]:
    """Export AEO/GEO visibility report, wrong facts, rival notes & outreach pack."""
    root = Path(root)
    st = get_geo_state(root)
    f = str(fmt or "json").strip().lower()
    if f == "markdown":
        f = "md"
    if f not in ("json", "csv", "md"):
        raise ValueError("Unsupported export format; expected 'json', 'csv', or 'md'")
    slug = _safe_slug(st["brand_name"], "brand")
    latest = st.get("latest_run") or {}

    if f == "json":
        payload = _clean_obj({
            "brand_name": st["brand_name"],
            "exported_at": _now_iso(),
            "brain_hash": st["brain_hash"],
            "summary": st["summary"],
            "latest_run": latest,
            "wrong_facts": st["wrong_facts"],
            "outreach": st["outreach"],
            "telemetry": st["telemetry"],
        })
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", f"{slug}-aeo-geo-pack.json"

    if f == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "record_type", "id", "title_or_query", "url_or_engine", "kind_or_stage",
            "status", "priority_or_rank", "notes_or_claim", "pitch_subject", "evidence_urls",
        ])
        for o in st["outreach"]:
            writer.writerow([
                "outreach",
                o.get("id", ""),
                _clean_text(o.get("title", "")),
                o.get("canonical_url", ""),
                o.get("kind", "article"),
                o.get("status", "new"),
                o.get("priority_score", 0),
                _clean_text(o.get("notes") or f"Observed {o.get('observation_count', 0)}x across {','.join(o.get('engines') or [])}"),
                _clean_text(o.get("subject", "")),
                " | ".join(o.get("evidence_urls") or []),
            ])
        for r in latest.get("results") or []:
            writer.writerow([
                "visibility",
                r.get("query_id", ""),
                _clean_text(r.get("query", "")),
                r.get("engine", ""),
                r.get("stage", ""),
                r.get("status", ""),
                r.get("mention_rank") or "",
                f"mentioned={r.get('brand_mentioned')} sentiment={r.get('sentiment')}",
                "",
                " | ".join(c.get("canonical_url", "") for c in (r.get("citations") or [])),
            ])
        for wf in st["wrong_facts"]:
            writer.writerow([
                "wrong_fact",
                wf.get("id", ""),
                _clean_text(wf.get("query", "")),
                wf.get("engine", ""),
                wf.get("mismatch_type", ""),
                wf.get("status", "open"),
                wf.get("source_fix_action", ""),
                _clean_text(f"{wf.get('ai_claim', '')} | Truth: {wf.get('brand_brain_truth', '')}"),
                "",
                " | ".join(wf.get("source_urls") or []),
            ])
        return _clean_text(buf.getvalue()).encode("utf-8"), "text/csv", f"{slug}-aeo-geo-pack.csv"

    # Markdown report
    lines = [
        f"# {st['brand_name']} - AEO / GEO Visibility & Outreach Pack",
        "",
        f"- **Generated**: {_now_iso()}",
        f"- **Brand Brain Hash**: `{st['brain_hash'][:12]}`",
        f"- **Mention Rate**: {latest.get('mention_rate') if latest.get('mention_rate') is not None else 'Unmeasured'}% "
        f"({latest.get('mentioned_count', 0)}/{latest.get('total_measured', 0)} measured)",
        "",
        "## Rival Notes & Competitor Map",
        "",
    ]
    for note in latest.get("rival_notes") or ["No rival diffs recorded yet."]:
        lines.append(f"- {_clean_text(note)}")
    lines.extend(["", "## Wrong Facts Flagged in AI Answers", ""])
    if st["wrong_facts"]:
        for wf in st["wrong_facts"]:
            lines.append(f"- **[{wf.get('mismatch_type')}] ({wf.get('engine')})**: {_clean_text(wf.get('ai_claim'))} | Truth: {_clean_text(wf.get('brand_brain_truth'))} | Fix: {wf.get('source_fix_action')}")
    else:
        lines.append("- No factual discrepancies detected.")
    lines.extend(["", "## Cited Publisher & Directory Outreach Queue", ""])
    for o in st["outreach"]:
        lines.append(f"### {o.get('title') or o.get('domain')} ({o.get('kind')} - {o.get('status')})")
        lines.append(f"- **URL**: {o.get('canonical_url')}")
        lines.append(f"- **Engines**: {', '.join(o.get('engines') or []) or 'n/a'} | **Priority**: {o.get('priority_score', 0)}")
        if o.get("subject"):
            lines.append(f"- **Subject**: {_clean_text(o['subject'])}")
        if o.get("body"):
            lines.append(f"\n```text\n{_clean_text(o['body'])}\n```")
        lines.append("")
    md_out = _clean_text("\n".join(lines).rstrip() + "\n")
    return md_out.encode("utf-8"), "text/markdown", f"{slug}-aeo-geo-pack.md"


# ------------------------------------------------------------------ AI Referrals & Search Console Telemetry

def _safe_float(v, default: float = 0.0) -> float:
    try:
        if v is None or str(v).strip() == "":
            return default
        return float(str(v).replace(",", "").replace("%", "").strip())
    except ValueError:
        return default


def _safe_int(v, default: int = 0) -> int:
    return int(round(_safe_float(v, float(default))))


def record_telemetry_snapshot(root: Path, payload_or_csv) -> dict:
    """Import CSV or structured JSON of AI referral sessions, GSC metrics, and manual engine checks."""
    root = Path(root)
    geo = _load_geo_state(root)
    tel = geo.setdefault("telemetry", {"periods": [], "gsc_queries": [], "manual_engines": []})
    periods: list[dict] = list(tel.get("periods") or [])
    gsc_queries: list[dict] = list(tel.get("gsc_queries") or [])
    manual_engines: list[dict] = list(tel.get("manual_engines") or [])

    ai_engines_map = {"chatgpt": 0, "perplexity": 0, "gemini": 0, "claude": 0, "copilot": 0}
    period_label = date.today().strftime("%Y-%m")
    gsc_clicks = 0
    gsc_impr = 0
    gsc_ctr: float | None = None
    gsc_pos: float | None = None
    new_queries: list[dict] = []

    if isinstance(payload_or_csv, dict) and payload_or_csv.get("csv"):
        csv_text = str(payload_or_csv["csv"])
        period_label = _clean_text(payload_or_csv.get("period") or period_label)
        payload_or_csv = csv_text

    if isinstance(payload_or_csv, str):
        reader = csv.DictReader(io.StringIO(payload_or_csv.strip()))
        rows = list(reader)
        if not rows:
            raise ValueError("CSV telemetry input contains no rows")
        for r in rows:
            rl = {str(k or "").strip().lower(): str(v or "").strip() for k, v in r.items()}
            if rl.get("period") or rl.get("month") or rl.get("date"):
                period_label = rl.get("period") or rl.get("month") or rl.get("date")[:7] or period_label
            src = (rl.get("source") or rl.get("channel") or rl.get("referrer") or rl.get("engine") or "").lower()
            if src:
                matched_src = next((k for k in ai_engines_map if k in src), None)
                if matched_src:
                    sess = _safe_int(rl.get("sessions") or rl.get("visits") or rl.get("clicks") or 0)
                    ai_engines_map[matched_src] += sess
            q_txt = rl.get("query") or rl.get("keyword") or rl.get("top_query") or ""
            if q_txt or "clicks" in rl or "impressions" in rl:
                cl = _safe_int(rl.get("clicks") or 0)
                imp = _safe_int(rl.get("impressions") or 0)
                pos = _safe_float(rl.get("position") or rl.get("avg_position") or 0)
                gsc_clicks += cl
                gsc_impr += imp
                if q_txt:
                    new_queries.append({
                        "query": _clean_text(q_txt),
                        "clicks": cl,
                        "impressions": imp,
                        "ctr": round((cl / imp) * 100.0, 2) if imp > 0 else _safe_float(rl.get("ctr") or 0),
                        "position": round(pos, 1) if pos > 0 else None,
                        "period": period_label,
                    })
    elif isinstance(payload_or_csv, dict):
        p = payload_or_csv
        period_label = _clean_text(p.get("period") or period_label)
        ai_raw = p.get("ai_referrals") or {}
        if isinstance(ai_raw, dict):
            for k in ai_engines_map:
                if k in ai_raw:
                    ai_engines_map[k] = _safe_int(ai_raw[k])
        gsc = p.get("gsc") or {}
        if isinstance(gsc, dict):
            gsc_clicks = _safe_int(gsc.get("clicks") or p.get("gsc_clicks") or 0)
            gsc_impr = _safe_int(gsc.get("impressions") or p.get("gsc_impressions") or 0)
            gsc_ctr = _safe_float(gsc["ctr"]) if gsc.get("ctr") is not None else None
            gsc_pos = _safe_float(gsc["avg_position"]) if gsc.get("avg_position") is not None else None
            for tq in gsc.get("top_queries") or []:
                if isinstance(tq, dict) and tq.get("query"):
                    cl = _safe_int(tq.get("clicks") or 0)
                    imp = _safe_int(tq.get("impressions") or 0)
                    new_queries.append({
                        "query": _clean_text(tq["query"]),
                        "clicks": cl,
                        "impressions": imp,
                        "ctr": round((cl / imp) * 100.0, 2) if imp > 0 else _safe_float(tq.get("ctr") or 0),
                        "position": round(_safe_float(tq.get("position") or 0), 1) or None,
                        "period": period_label,
                    })
        for me in p.get("manual_engines") or []:
            if isinstance(me, dict) and me.get("engine"):
                eng = str(me["engine"]).strip().lower()
                tot = _safe_int(me.get("total") or 0)
                ment = _safe_int(me.get("mentioned") or 0)
                rec_m = {
                    "engine": eng,
                    "period": period_label,
                    "mentioned": ment,
                    "total": tot,
                    "mention_rate": round((ment / tot) * 100.0, 1) if tot > 0 else None,
                    "notes": _clean_text(me.get("notes") or ""),
                    "recorded_at": _now_iso(),
                }
                manual_engines = [m for m in manual_engines if not (m.get("engine") == eng and m.get("period") == period_label)]
                manual_engines.insert(0, rec_m)
    else:
        raise ValueError("Telemetry payload must be JSON dict or CSV string")

    ai_total = sum(ai_engines_map.values())
    if gsc_ctr is None and gsc_impr > 0:
        gsc_ctr = round((gsc_clicks / gsc_impr) * 100.0, 2)

    prev_other = [x for x in periods if x.get("period") != period_label]
    prev_p = prev_other[0] if prev_other else None
    ai_delta = None
    gsc_delta = None
    gsc_impr_delta = None
    if prev_p:
        if (prev_p.get("ai_referrals_total") or 0) > 0:
            ai_delta = round(((ai_total - prev_p["ai_referrals_total"]) / prev_p["ai_referrals_total"]) * 100.0, 1)
        if (prev_p.get("gsc_clicks") or 0) > 0:
            gsc_delta = round(((gsc_clicks - prev_p["gsc_clicks"]) / prev_p["gsc_clicks"]) * 100.0, 1)
        if (prev_p.get("gsc_impressions") or 0) > 0:
            gsc_impr_delta = round(((gsc_impr - prev_p["gsc_impressions"]) / prev_p["gsc_impressions"]) * 100.0, 1)

    snap = _clean_obj({
        "period": period_label,
        "ai_referrals": ai_engines_map,
        "ai_referrals_total": ai_total,
        "ai_referrals_delta_pct": ai_delta,
        "gsc_clicks": gsc_clicks,
        "gsc_impressions": gsc_impr,
        "gsc_ctr": gsc_ctr,
        "gsc_avg_position": gsc_pos,
        "gsc_clicks_delta_pct": gsc_delta,
        "gsc_impressions_delta_pct": gsc_impr_delta,
        "recorded_at": _now_iso(),
    })

    periods = [snap, *prev_other]
    periods.sort(key=lambda x: str(x.get("period") or ""), reverse=True)
    if new_queries:
        q_map = {(q["query"].lower(), q.get("period")): q for q in gsc_queries}
        for nq in new_queries:
            q_map[(nq["query"].lower(), nq.get("period"))] = nq
        gsc_queries = sorted(q_map.values(), key=lambda x: int(x.get("clicks") or 0), reverse=True)[:100]

    tel["periods"] = periods[:24]
    tel["gsc_queries"] = gsc_queries
    tel["manual_engines"] = manual_engines[:30]
    geo["telemetry"] = tel
    _save_geo_state(root, geo)

    return {
        "ok": True,
        "snapshot": snap,
        "telemetry": tel,
        "summary": _compute_geo_summary(geo),
    }


# ------------------------------------------------------------------ Module 2: Technical SEO, AI Crawlers & llms.txt

def generate_llms_txt(root: Path) -> str:
    """Generate a crisp standard /llms.txt document directly from Brand Brain."""
    root = Path(root)
    truth = _brand_truth(root)
    base = truth["store_url"] or "https://example.com"
    fallback_pitch = f"{truth['brand_name']} official D2C storefront in {truth['category']}."
    lines = [
        f"# {truth['brand_name']}",
        "",
        f"> {truth['elevator_pitch'] or truth['story'] or fallback_pitch}",
        "",
        "## Brand & Store Summary",
        "",
        f"- **Website**: {base}",
        f"- **Category**: {truth['category']}",
        f"- **Currency**: {truth['currency']}",
    ]
    if truth["cod_allowed"] is False:
        lines.append("- **Payment Policy**: Prepaid orders (COD not offered)")
    elif truth["cod_allowed"] is True:
        lines.append("- **Payment Policy**: Prepaid and Cash on Delivery supported")
    if truth["price_range"]:
        lines.append(f"- **Price Range**: {truth['price_range']}")

    lines.extend(["", "## Hero & Catalog Products", ""])
    if truth["catalog"]:
        for p in truth["catalog"][:20]:
            purl = p.get("url") or base
            price_s = f" ({p['price']})" if p.get("price") else ""
            desc = p.get("what_it_is") or p.get("core_benefit") or truth["category"]
            lines.append(f"- [{p['name']}]({purl}){price_s}: {desc}")
    else:
        lines.append(f"- [{truth['hero_product']}]({base}): Flagship {truth['category']} product")

    if truth["usps"]:
        lines.extend(["", "## Key Differentiators", ""])
        for u in truth["usps"][:6]:
            lines.append(f"- {u}")

    if truth["offers"]:
        lines.extend(["", "## Active Bundles & Standing Offers", ""])
        for o in truth["offers"][:5]:
            lines.append(f"- {o}")

    if truth["recent_changes"]:
        lines.extend(["", "## Recent Storefront Updates", ""])
        for ch in truth["recent_changes"][:5]:
            lines.append(f"- {ch.get('date', '')}: {ch.get('type', 'Update')} - {ch.get('description', '')}")

    lines.extend([
        "",
        "## Canonical Pages",
        "",
        f"- [Home]({base}/)",
        f"- [All Products]({base}/collections/all)",
        f"- [About]({base}/pages/about)",
        f"- [FAQ]({base}/pages/faq)",
        "",
    ])
    return _clean_text("\n".join(lines)) + "\n"


def _parse_robots_txt(robots_body: str) -> dict:
    """Parse robots.txt groups and evaluate AI crawler directives."""
    groups: list[dict] = []
    current_agents: list[str] = []
    current_rules: list[tuple[str, str]] = []
    sitemaps: list[str] = []

    for raw in str(robots_body or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, val = line.split(":", 1)
        fl = field.strip().lower()
        val = val.strip()
        if fl == "sitemap":
            if val and val not in sitemaps:
                sitemaps.append(val)
        elif fl == "user-agent":
            if current_rules and current_agents:
                groups.append({"agents": current_agents, "rules": current_rules})
                current_agents = []
                current_rules = []
            current_agents.append(val.lower())
        elif fl in ("allow", "disallow"):
            if not current_agents:
                current_agents = ["*"]
            current_rules.append((fl, val))
    if current_agents:
        groups.append({"agents": current_agents, "rules": current_rules})

    def _eval_bot(bot: str) -> dict:
        bl = bot.lower()
        matched_groups = [g for g in groups if bl in g["agents"]]
        if not matched_groups:
            matched_groups = [g for g in groups if "*" in g["agents"]]
        rules = [r for g in matched_groups for r in g["rules"]]
        if not rules:
            return {"bot": bot, "status": "allowed", "rule": "No disallow rule (default allow)"}
        # Longest path match wins (Allow wins ties)
        root_rules = [(op, path) for op, path in rules if path in ("/", "")]
        disallows = [path for op, path in rules if op == "disallow" and path]
        allows = [path for op, path in rules if op == "allow" and path]
        if "/" in [p for op, p in rules if op == "disallow"] and "/" not in allows:
            return {"bot": bot, "status": "blocked", "rule": "Disallow: /"}
        if disallows and "/" not in allows:
            return {"bot": bot, "status": "partial", "rule": f"Disallow: {', '.join(disallows[:3])}"}
        if root_rules and any(op == "allow" for op, _ in root_rules):
            return {"bot": bot, "status": "allowed", "rule": "Allow: /"}
        return {"bot": bot, "status": "allowed", "rule": "Allowed"}

    bots = [_eval_bot(bot) for bot in AI_CRAWLERS]
    return {"bots": bots, "sitemaps": sitemaps, "raw_excerpt": _clean_text(str(robots_body or "")[:600])}


def _parse_sitemap_xml(xml_text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, sub_sitemap_urls) from XML sitemap."""
    urls: list[str] = []
    subs: list[str] = []
    try:
        root_el = ET.fromstring(str(xml_text or "").strip())
    except ET.ParseError:
        return urls, subs
    for parent in root_el.iter():
        ptag = parent.tag.split("}")[-1].lower()
        if ptag not in ("url", "sitemap"):
            continue
        for child in parent:
            if child.tag.split("}")[-1].lower() == "loc" and child.text:
                loc = child.text.strip()
                if not loc:
                    continue
                if ptag == "sitemap":
                    subs.append(loc)
                else:
                    urls.append(loc)
    return urls, subs


def _extract_json_ld_objects(raw_blocks: list[str]) -> tuple[list[dict], list[str]]:
    """Parse JSON-LD script blocks into flattened schema objects and error messages."""
    objs: list[dict] = []
    errors: list[str] = []

    def _collect(node):
        if isinstance(node, dict):
            if "@graph" in node and isinstance(node["@graph"], list):
                for g in node["@graph"]:
                    _collect(g)
            if "@type" in node:
                objs.append(node)
        elif isinstance(node, list):
            for x in node:
                _collect(x)

    for raw in raw_blocks:
        try:
            parsed = json.loads(raw)
            _collect(parsed)
        except ValueError as exc:
            errors.append(f"Invalid JSON-LD syntax: {exc}")
    return objs, errors


def _validate_ecommerce_json_ld(objs: list[dict], page_url: str, is_home: bool) -> dict:
    """Validate Product, Offer, AggregateRating, BreadcrumbList, FAQPage, Organization schemas."""
    types: set[str] = set()
    issues: list[str] = []
    offer_details: list[dict] = []

    for obj in objs:
        t = obj.get("@type")
        tlist = t if isinstance(t, list) else [t]
        for tn in tlist:
            if tn:
                types.add(str(tn))
        if "Product" in tlist:
            offers = obj.get("offers")
            if isinstance(offers, dict):
                offers_list = [offers]
            elif isinstance(offers, list):
                offers_list = [o for o in offers if isinstance(o, dict)]
            else:
                offers_list = []
            if not offers_list:
                issues.append("Product schema missing Offer object")
            for off in offers_list:
                types.add("Offer")
                pr = off.get("price") or ((off.get("priceSpecification") or {}).get("price") if isinstance(off.get("priceSpecification"), dict) else None)
                cur = off.get("priceCurrency")
                avail = off.get("availability")
                offer_details.append({"price": pr, "currency": cur, "availability": avail})
                if pr in (None, ""):
                    issues.append("Offer schema missing price")
                if not cur:
                    issues.append("Offer schema missing priceCurrency")
                if not avail:
                    issues.append("Offer schema missing availability")
            if obj.get("aggregateRating"):
                types.add("AggregateRating")
        elif "Offer" in tlist:
            if not obj.get("price"):
                issues.append("Offer schema missing price")
            if not obj.get("priceCurrency"):
                issues.append("Offer schema missing priceCurrency")

    if "/products/" in page_url.lower() and "Product" not in types:
        issues.append("Product page missing Product JSON-LD schema")
    if is_home and "Organization" not in types and "WebSite" not in types:
        issues.append("Homepage missing Organization JSON-LD schema")

    return {
        "types": sorted(types),
        "offer_details": offer_details,
        "issues": issues,
    }


def _detect_ai_slop_and_stale(text: str, word_count: int, title: str, meta_desc: str, is_utility: bool) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    low = str(text or "").lower()
    if not is_utility and word_count < 160:
        reasons.append(f"Thin content ({word_count} visible words; target >= 300)")
    slop_hits = [p for p in AI_SLOP_PHRASES if p in low]
    if len(slop_hits) >= 2:
        reasons.append(f"Generic AI-slop phrasing detected ({', '.join(slop_hits[:3])})")
    if text.count(EM_DASH) >= 3:
        reasons.append(f"Excessive em dashes ({text.count(EM_DASH)})")
    cur_yr = datetime.now().year
    stale_years = [str(y) for y in range(2019, cur_yr - 1) if re.search(rf"\b(?:best|guide|review|top|updated)\b[^.\n]{{0,30}}\b{y}\b", low)]
    if stale_years:
        reasons.append(f"Stale year reference ({stale_years[0]})")
    if not meta_desc and not is_utility:
        reasons.append("Missing meta description")
    if not title:
        reasons.append("Missing <title> tag")
    return bool(reasons), reasons


def _load_audit_state(root: Path) -> dict:
    p = _desk_dir(root) / "audit.json"
    data = _read_json(p, {"latest": None, "history": [], "updated_at": None})
    if not isinstance(data, dict):
        data = {"latest": None, "history": [], "updated_at": None}
    data.setdefault("latest", None)
    data.setdefault("history", [])
    return data


def _save_audit_state(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "audit.json", data)
    return data


def get_audit_state(root: Path) -> dict:
    root = Path(root)
    truth = _brand_truth(root)
    st = _load_audit_state(root)
    env = env_util.load_env(root)
    return {
        "brand_name": truth["brand_name"],
        "store_url": truth["store_url"],
        "brain_hash": truth["brain_hash"],
        "llms_txt": generate_llms_txt(root),
        "latest": st.get("latest"),
        "history": st.get("history") or [],
        "providers": {
            "firecrawl": bool(env.get("FIRECRAWL_API_KEY")),
        },
        "updated_at": st.get("updated_at"),
    }


def run_seo_audit(
    root: Path,
    base_url: str = "",
    max_pages: int = 15,
    extra_urls: list[str] | None = None,
    fetcher=None,
) -> dict:
    """Crawl robots.txt, llms.txt, sitemap.xml, and up to max_pages URLs for technical + AI SEO audit."""
    root = Path(root)
    truth = _brand_truth(root)
    target_base = str(base_url or truth["store_url"] or "").strip()
    if not target_base:
        raise ValueError("Storefront URL is required (pass base_url or set Website in brand-guidelines.md)")
    base = _normalize_base_url(target_base)
    base_host = _normalize_host(urllib.parse.urlsplit(base).netloc)
    limit_pages = max(1, min(30, int(max_pages or 15)))

    # 1. robots.txt
    rob_st, rob_raw, _, _ = _call_fetcher(fetcher, f"{base}/robots.txt", method="GET", timeout=10, max_bytes=200_000)
    rob_text = rob_raw.decode("utf-8", errors="replace") if rob_st == 200 and rob_raw else ""
    robots_info = _parse_robots_txt(rob_text)
    robots_info["present"] = rob_st == 200
    robots_info["status_code"] = rob_st

    # 2. /llms.txt
    llms_st, llms_raw, _, _ = _call_fetcher(fetcher, f"{base}/llms.txt", method="GET", timeout=10, max_bytes=200_000)
    llms_body = llms_raw.decode("utf-8", errors="replace").strip() if llms_st == 200 and llms_raw else ""
    llms_present = llms_st == 200 and len(llms_body) >= 20
    llms_info = {
        "url": f"{base}/llms.txt",
        "status_code": llms_st,
        "present": llms_present,
        "status": "present" if llms_present else ("empty" if llms_st == 200 else "missing"),
        "bytes": len(llms_raw or b"") if llms_st == 200 else 0,
        "line_count": len(llms_body.splitlines()) if llms_body else 0,
    }

    # 3. sitemap.xml (plus robots Sitemaps)
    sitemap_urls: list[str] = []
    sitemap_candidates = [f"{base}/sitemap.xml", *robots_info.get("sitemaps", [])]
    sitemap_present = False
    seen_sm: set[str] = set()
    for sm_url in sitemap_candidates[:4]:
        try:
            sm_c = _canonicalize_url(sm_url)
        except ValueError:
            continue
        if sm_c in seen_sm:
            continue
        seen_sm.add(sm_c)
        sm_st, sm_raw, _, _ = _call_fetcher(fetcher, sm_c, method="GET", timeout=10, max_bytes=500_000)
        if sm_st == 200 and sm_raw:
            sitemap_present = True
            urls_found, sub_sms = _parse_sitemap_xml(sm_raw.decode("utf-8", errors="replace"))
            sitemap_urls.extend(urls_found)
            for sub in sub_sms[:2]:
                if sub not in seen_sm:
                    seen_sm.add(sub)
                    sst, sraw, _, _ = _call_fetcher(fetcher, sub, method="GET", timeout=10, max_bytes=500_000)
                    if sst == 200 and sraw:
                        u2, _ = _parse_sitemap_xml(sraw.decode("utf-8", errors="replace"))
                        sitemap_urls.extend(u2)

    # 4. Seed crawl queue
    queue: list[str] = [f"{base}/"]
    for u in extra_urls or []:
        try:
            cu = _canonicalize_url(u)
            if _normalize_host(urllib.parse.urlsplit(cu).netloc) == base_host:
                queue.append(cu)
        except ValueError:
            pass
    for prod in truth["catalog"]:
        if prod.get("url"):
            try:
                cu = _canonicalize_url(prod["url"])
                if _normalize_host(urllib.parse.urlsplit(cu).netloc) == base_host:
                    queue.append(cu)
            except ValueError:
                pass
    for su in sitemap_urls:
        try:
            cu = _canonicalize_url(su)
            if _normalize_host(urllib.parse.urlsplit(cu).netloc) == base_host:
                queue.append(cu)
        except ValueError:
            pass

    dedup_queue: list[str] = []
    queued_set: set[str] = set()
    for q_u in queue:
        if q_u not in queued_set:
            queued_set.add(q_u)
            dedup_queue.append(q_u)

    crawled_pages: list[dict] = []
    crawled_by_url: dict[str, dict] = {}
    idx = 0
    while idx < len(dedup_queue) and len(crawled_pages) < limit_pages:
        page_url = dedup_queue[idx]
        idx += 1
        st, raw, ctype, _ = _call_fetcher(fetcher, page_url, method="GET", timeout=12, max_bytes=600_000, max_redirects=5)
        if (st == 0 or st in (403, 429)) and fetcher is None:
            st2, raw2, ctype2 = _firecrawl_scrape_html(root, page_url)
            if st2 == 200 and raw2:
                st, raw, ctype = st2, raw2, ctype2

        html_text = raw.decode("utf-8", errors="replace") if raw else ""
        is_html = ("html" in ctype or "<html" in html_text.lower() or "<head" in html_text.lower() or st == 200)
        parser = _CitationHTMLParser()
        if html_text and is_html:
            try:
                parser.feed(html_text)
            except Exception:
                pass

        title = _clean_text(parser.title)
        meta_desc = _clean_text(parser.meta.get("description") or "")
        canon_raw = parser.canonical.strip()
        canon_resolved = ""
        canon_matches = True
        if canon_raw:
            try:
                canon_resolved = _canonicalize_url(urllib.parse.urljoin(page_url, canon_raw))
                canon_matches = (canon_resolved == _canonicalize_url(page_url))
            except ValueError:
                canon_matches = False
        else:
            canon_matches = False

        imgs_total = len(parser.images)
        imgs_missing_alt = sum(1 for im in parser.images if not im["has_alt"])
        alt_cov = round(((imgs_total - imgs_missing_alt) / imgs_total) * 100.0, 1) if imgs_total > 0 else 100.0

        words = re.findall(r"\b\w+\b", parser.visible_text)
        word_count = len(words)
        is_home = page_url.rstrip("/") == base.rstrip("/")
        is_utility = any(k in page_url.lower() for k in ("/cart", "/checkout", "/account", "/search"))

        json_objs, json_errs = _extract_json_ld_objects(parser.json_ld_raw)
        schema_info = _validate_ecommerce_json_ld(json_objs, page_url, is_home=is_home)
        schema_info["errors"] = json_errs

        needs_refresh, refresh_reasons = _detect_ai_slop_and_stale(parser.visible_text, word_count, title, meta_desc, is_utility)

        # Internal links discovery
        internal_links: list[str] = []
        for lnk in parser.links:
            href = lnk.get("href") or ""
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            abs_u = urllib.parse.urljoin(page_url, href)
            try:
                cu = _canonicalize_url(abs_u)
            except ValueError:
                continue
            parsed_cu = urllib.parse.urlsplit(cu)
            if _normalize_host(parsed_cu.netloc) != base_host:
                continue
            if re.search(r"\.(?:jpg|jpeg|png|webp|gif|svg|css|js|pdf|xml|zip)$", parsed_cu.path, re.I):
                continue
            if cu not in internal_links:
                internal_links.append(cu)
            if cu not in queued_set and len(dedup_queue) < limit_pages * 3:
                queued_set.add(cu)
                dedup_queue.append(cu)

        og_present = bool(parser.meta.get("og:title") and (parser.meta.get("og:description") or parser.meta.get("og:image")))
        h_skip = False
        for a, b in zip(parser.headings_seq, parser.headings_seq[1:]):
            if b - a > 1:
                h_skip = True
                break

        page_rec = _clean_obj({
            "url": page_url,
            "status_code": st,
            "title": title,
            "title_len": len(title),
            "meta_description": meta_desc,
            "meta_len": len(meta_desc),
            "canonical": canon_resolved or canon_raw,
            "canonical_matches": canon_matches,
            "h1_count": len(parser.h1),
            "h1": [_clean_text(x) for x in parser.h1[:3]],
            "h2_count": len(parser.h2),
            "heading_hierarchy_skip": h_skip,
            "img_total": imgs_total,
            "img_missing_alt": imgs_missing_alt,
            "alt_coverage_pct": alt_cov,
            "word_count": word_count,
            "internal_links_count": len(internal_links),
            "internal_links": internal_links[:40],
            "og_complete": og_present,
            "json_ld_types": schema_info["types"],
            "json_ld_issues": [*json_errs, *schema_info["issues"]],
            "offer_details": schema_info["offer_details"],
            "needs_refresh": needs_refresh,
            "refresh_reasons": refresh_reasons,
            "robots_meta": _clean_text(parser.meta.get("robots") or ""),
            "snippet_title_head": _clean_text(html_text[:400]),
        })
        crawled_pages.append(page_rec)
        crawled_by_url[page_url] = page_rec

    # Detect broken internal links among crawled pages
    broken_internal_links: list[dict] = []
    for p in crawled_pages:
        for target in p["internal_links"]:
            t_rec = crawled_by_url.get(target)
            if t_rec and (t_rec["status_code"] >= 400 or t_rec["status_code"] == 0):
                broken_internal_links.append({"from": p["url"], "to": target, "status_code": t_rec["status_code"]})

    # Build prioritized issues list with Before/After HTML or Shopify Liquid fixes
    issues: list[dict] = []

    blocked_bots = [b for b in robots_info["bots"] if b["status"] in ("blocked", "partial")]
    if blocked_bots or not robots_info["present"]:
        bot_names = ", ".join(b["bot"] for b in blocked_bots) if blocked_bots else "robots.txt missing"
        issues.append({
            "id": "iss_ai_robots",
            "severity": "critical" if any(b["status"] == "blocked" for b in blocked_bots) else "medium",
            "category": "ai_crawlers",
            "title": f"AI Crawlers Restricted or Missing robots.txt ({bot_names})",
            "affected_urls": [f"{base}/robots.txt"],
            "captured_excerpt": robots_info["raw_excerpt"] or f"GET {base}/robots.txt returned HTTP {robots_info['status_code']}",
            "explanation": "Search-grounded AI engines (ChatGPT Search, Perplexity, Claude, Gemini) rely on GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot, and Google-Extended to index live product specs and pricing.",
            "remediation_before": robots_info["raw_excerpt"] or "User-agent: GPTBot\nDisallow: /",
            "remediation_after": (
                "User-agent: GPTBot\nAllow: /\n\n"
                "User-agent: OAI-SearchBot\nAllow: /\n\n"
                "User-agent: ClaudeBot\nAllow: /\n\n"
                "User-agent: PerplexityBot\nAllow: /\n\n"
                "User-agent: Google-Extended\nAllow: /\n\n"
                f"Sitemap: {base}/sitemap.xml"
            ),
            "acceptance_criteria": f"GET {base}/robots.txt returns HTTP 200 and explicitly allows GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot, and Google-Extended.",
        })

    if not llms_info["present"]:
        issues.append({
            "id": "iss_llms_txt",
            "severity": "high",
            "category": "llms_txt",
            "title": "Missing /llms.txt Storefront Specification File",
            "affected_urls": [f"{base}/llms.txt"],
            "captured_excerpt": f"GET {base}/llms.txt -> HTTP {llms_info['status_code']}",
            "explanation": "A standard /llms.txt file gives AI answer engines an authoritative index of canonical SKUs, verified pricing, shipping/payment policies, and storefront links.",
            "remediation_before": f"HTTP {llms_info['status_code']} on {base}/llms.txt",
            "remediation_after": generate_llms_txt(root)[:600],
            "acceptance_criteria": f"GET {base}/llms.txt returns HTTP 200 text/plain with brand overview, hero products, and canonical links.",
        })

    if not sitemap_present:
        issues.append({
            "id": "iss_sitemap",
            "severity": "high",
            "category": "ai_crawlers",
            "title": "XML Sitemap Missing or Unreachable",
            "affected_urls": [f"{base}/sitemap.xml"],
            "captured_excerpt": f"Checked {base}/sitemap.xml with 0 indexed URLs",
            "explanation": "Both Google Search Console and AI crawlers use sitemap.xml to discover product and collection URLs cleanly.",
            "remediation_before": "No valid XML <urlset> found at /sitemap.xml",
            "remediation_after": f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url><loc>{base}/</loc></url>\n</urlset>',
            "acceptance_criteria": f"GET {base}/sitemap.xml returns HTTP 200 XML with canonical product/collection URLs.",
        })

    bad_status_pages = [p for p in crawled_pages if p["status_code"] >= 400 or p["status_code"] == 0]
    if bad_status_pages:
        issues.append({
            "id": "iss_http_errors",
            "severity": "critical",
            "category": "links",
            "title": f"{len(bad_status_pages)} Page(s) Returned HTTP Error or Timeout",
            "affected_urls": [p["url"] for p in bad_status_pages],
            "captured_excerpt": "; ".join(f"{p['url']} (HTTP {p['status_code']})" for p in bad_status_pages[:3]),
            "explanation": "Broken URLs drop out of organic search and fail AI citation retrieval.",
            "remediation_before": f"Status {bad_status_pages[0]['status_code']} on {bad_status_pages[0]['url']}",
            "remediation_after": "Restore page HTTP 200 or configure a permanent 301 redirect in Shopify Online Store -> Navigation -> URL Redirects.",
            "acceptance_criteria": "All crawled storefront URLs return HTTP 200 (or clean 301 to live canonical target).",
        })

    canon_bad = [p for p in crawled_pages if p["status_code"] == 200 and not p["canonical_matches"]]
    if canon_bad:
        ex = canon_bad[0]
        issues.append({
            "id": "iss_canonical",
            "severity": "high",
            "category": "canonical",
            "title": f"{len(canon_bad)} Page(s) Missing or Mismatched Canonical Tag",
            "affected_urls": [p["url"] for p in canon_bad],
            "captured_excerpt": f"Page {ex['url']} -> canonical='{ex['canonical'] or 'MISSING'}'",
            "explanation": "Missing or query-parameter-polluted canonical links split ranking signals across duplicate URLs.",
            "remediation_before": f'<link rel="canonical" href="{ex["canonical"]}">' if ex["canonical"] else "<!-- No <link rel=\"canonical\"> in <head> -->",
            "remediation_after": '<!-- Shopify theme.liquid inside <head> -->\n<link rel="canonical" href="{{ canonical_url }}">',
            "acceptance_criteria": "Every indexable HTML page emits a self-referencing <link rel=\"canonical\"> free of tracking parameters.",
        })

    schema_bad = [p for p in crawled_pages if p["status_code"] == 200 and (p["json_ld_issues"] or not p["json_ld_types"])]
    if schema_bad:
        ex = schema_bad[0]
        issues.append({
            "id": "iss_jsonld",
            "severity": "high",
            "category": "schema",
            "title": f"{len(schema_bad)} Page(s) Missing or Incomplete E-Commerce JSON-LD",
            "affected_urls": [p["url"] for p in schema_bad],
            "captured_excerpt": "; ".join(ex["json_ld_issues"][:3]) or f"No JSON-LD found on {ex['url']}",
            "explanation": "Rich Product + Offer (price, priceCurrency, availability) and FAQPage JSON-LD prevent AI engines from hallucinating wrong prices or stock status.",
            "remediation_before": f"Detected JSON-LD types on {ex['url']}: {', '.join(ex['json_ld_types']) or 'None'}",
            "remediation_after": (
                '<script type="application/ld+json">\n'
                '{\n'
                '  "@context": "https://schema.org",\n'
                '  "@type": "Product",\n'
                '  "name": "{{ product.title | escape }}",\n'
                '  "offers": {\n'
                '    "@type": "Offer",\n'
                '    "price": "{{ product.selected_or_first_available_variant.price | money_without_currency }}",\n'
                f'    "priceCurrency": "{truth["currency"]}",\n'
                '    "availability": "https://schema.org/{% if product.available %}InStock{% else %}OutOfStock{% endif %}"\n'
                '  }\n'
                '}\n'
                '</script>'
            ),
            "acceptance_criteria": "Product pages validate with Product + Offer (price, priceCurrency, availability), and homepage validates Organization.",
        })

    meta_bad = [p for p in crawled_pages if p["status_code"] == 200 and (not p["title"] or not p["meta_description"] or p["h1_count"] != 1)]
    if meta_bad:
        ex = meta_bad[0]
        issues.append({
            "id": "iss_meta_h1",
            "severity": "medium",
            "category": "meta",
            "title": f"{len(meta_bad)} Page(s) Need Title, Meta Description, or Single H1 Fix",
            "affected_urls": [p["url"] for p in meta_bad],
            "captured_excerpt": f"Title='{ex['title'][:50]}' | Meta len={ex['meta_len']} | H1 count={ex['h1_count']}",
            "explanation": "Clear unique titles (30-60 chars), meta descriptions (70-160 chars), and exactly 1 H1 improve both SERP CTR and LLM extraction.",
            "remediation_before": f"<title>{ex['title'] or 'Missing'}</title>\n<!-- H1 count: {ex['h1_count']} -->",
            "remediation_after": f"<title>{{{{ page_title }}}} | {truth['brand_name']}</title>\n<meta name=\"description\" content=\"{{{{ page_description | escape }}}}\">\n<h1>{{{{ product.title | default: page.title }}}}</h1>",
            "acceptance_criteria": "Each page has 1 H1, title 30-65 chars, and non-empty meta description 70-160 chars.",
        })

    alt_bad = [p for p in crawled_pages if p["status_code"] == 200 and p["img_missing_alt"] > 0]
    if alt_bad:
        ex = alt_bad[0]
        issues.append({
            "id": "iss_img_alt",
            "severity": "medium",
            "category": "images",
            "title": f"{len(alt_bad)} Page(s) Have Images Missing Alt Attributes",
            "affected_urls": [p["url"] for p in alt_bad],
            "captured_excerpt": f"{ex['url']}: {ex['img_missing_alt']}/{ex['img_total']} images missing alt",
            "explanation": "Descriptive image alt tags improve Google Image rankings, accessibility, and multimodal AI indexing.",
            "remediation_before": '<img src="{{ image | image_url }}">',
            "remediation_after": '<img src="{{ image | image_url }}" alt="{{ image.alt | default: product.title | escape }}">',
            "acceptance_criteria": "100% of product and editorial <img> elements include descriptive non-empty alt attributes.",
        })

    if broken_internal_links:
        issues.append({
            "id": "iss_broken_links",
            "severity": "high",
            "category": "links",
            "title": f"{len(broken_internal_links)} Broken Internal Link(s) Detected",
            "affected_urls": sorted({b["to"] for b in broken_internal_links}),
            "captured_excerpt": f"{broken_internal_links[0]['from']} -> {broken_internal_links[0]['to']} (HTTP {broken_internal_links[0]['status_code']})",
            "explanation": "Broken internal links waste crawl budget and leak authority across collections and PDPs.",
            "remediation_before": f'<a href="{broken_internal_links[0]["to"]}">Link</a>',
            "remediation_after": f'<a href="{base}/collections/all">Shop All Products</a>',
            "acceptance_criteria": "Zero internal href links resolve to 4xx/5xx HTTP status codes.",
        })

    refresh_pages = [p for p in crawled_pages if p["status_code"] == 200 and p["needs_refresh"]]
    if refresh_pages:
        ex = refresh_pages[0]
        issues.append({
            "id": "iss_stale_thin",
            "severity": "medium",
            "category": "content_quality",
            "title": f"{len(refresh_pages)} Thin, Stale, or Generic Copy Page(s) Flagged for Refresh",
            "affected_urls": [p["url"] for p in refresh_pages],
            "captured_excerpt": f"{ex['url']}: {'; '.join(ex['refresh_reasons'])}",
            "explanation": "Thin or generic pages struggle to earn organic traffic and AI citations; refresh with answer-first Brand Brain specs.",
            "remediation_before": f"{ex['word_count']} words ({'; '.join(ex['refresh_reasons'])})",
            "remediation_after": "Open Content Studio -> Page Refresh to add a 40-60 word answer-first summary, verified Brand Brain specs, and FAQPage JSON-LD.",
            "acceptance_criteria": "Content pages exceed 300 words with zero AI-slop clichés, current-year specs, and structured FAQPage schema.",
        })

    # Scoring (0-100)
    ok_pages = [p for p in crawled_pages if p["status_code"] == 200]
    n_ok = max(1, len(ok_pages))
    n_all = max(1, len(crawled_pages))
    pts_http = round(20 * (len(ok_pages) / n_all)) if crawled_pages else 0
    meta_ok_cnt = sum(1 for p in ok_pages if p["title"] and p["meta_description"] and p["canonical_matches"] and p["h1_count"] == 1)
    pts_meta = round(25 * (meta_ok_cnt / n_ok)) if ok_pages else 0
    depth_ok_cnt = sum(1 for p in ok_pages if p["alt_coverage_pct"] >= 80 and not p["needs_refresh"])
    pts_depth = round(20 * (depth_ok_cnt / n_ok)) if ok_pages else 0
    schema_ok_cnt = sum(1 for p in ok_pages if p["json_ld_types"] and not p["json_ld_issues"])
    schema_cov_pct = round((schema_ok_cnt / n_ok) * 100.0, 1) if ok_pages else 0.0
    pts_schema = round(20 * (schema_ok_cnt / n_ok)) if ok_pages else 0
    ai_bot_allow_cnt = sum(1 for b in robots_info["bots"] if b["status"] == "allowed")
    pts_ai = round(10 * (ai_bot_allow_cnt / len(AI_CRAWLERS))) + (5 if llms_info["present"] else 0)

    health_score = max(0, min(100, pts_http + pts_meta + pts_depth + pts_schema + pts_ai))
    ai_readiness_score = max(0, min(100, round(45 * (ai_bot_allow_cnt / len(AI_CRAWLERS)) + (30 if llms_info["present"] else 0) + 25 * (schema_ok_cnt / n_ok))))

    sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    issues.sort(key=lambda x: sev_rank.get(x["severity"], 9))

    report = _clean_obj({
        "id": _new_id("aud"),
        "base_url": base,
        "created_at": _now_iso(),
        "brain_hash": truth["brain_hash"],
        "health_score": health_score,
        "ai_readiness_score": ai_readiness_score,
        "schema_coverage_pct": schema_cov_pct,
        "pages_crawled": len(crawled_pages),
        "pages_ok": len(ok_pages),
        "priority_issues_count": sum(1 for i in issues if i["severity"] in ("critical", "high")),
        "robots": robots_info,
        "llms_txt_check": llms_info,
        "sitemap": {"present": sitemap_present, "url_count": len(sitemap_urls), "sitemaps": sorted(seen_sm)},
        "broken_internal_links": broken_internal_links,
        "issues": issues,
        "pages": crawled_pages,
        "refresh_candidates": [p["url"] for p in refresh_pages],
    })

    st_aud = _load_audit_state(root)
    hist_item = {
        "id": report["id"],
        "base_url": base,
        "created_at": report["created_at"],
        "health_score": health_score,
        "ai_readiness_score": ai_readiness_score,
        "schema_coverage_pct": schema_cov_pct,
        "pages_crawled": len(crawled_pages),
        "issues_count": len(issues),
    }
    st_aud["latest"] = report
    st_aud["history"] = [hist_item, *(st_aud.get("history") or [])][:20]
    _save_audit_state(root, st_aud)

    return {"ok": True, "audit": report, "llms_txt": generate_llms_txt(root)}


# ------------------------------------------------------------------ Module 3: Content, Comparison & Free-Tool Studio

def _load_content_state(root: Path) -> dict:
    p = _desk_dir(root) / "content.json"
    data = _read_json(p, {"assets": [], "updated_at": None})
    if not isinstance(data, dict):
        data = {"assets": [], "updated_at": None}
    data.setdefault("assets", [])
    return data


def _save_content_state(root: Path, data: dict) -> dict:
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "content.json", data)
    return data


def get_content_state(root: Path) -> dict:
    root = Path(root)
    truth = _brand_truth(root)
    st = _load_content_state(root)
    aud = _load_audit_state(root).get("latest") or {}
    refresh_pages = [
        {"url": p["url"], "title": p.get("title") or p["url"], "reasons": p.get("refresh_reasons") or []}
        for p in (aud.get("pages") or [])
        if p.get("needs_refresh")
    ]
    env = env_util.load_env(root)
    return {
        "brand_name": truth["brand_name"],
        "store_url": truth["store_url"],
        "brain_hash": truth["brain_hash"],
        "hero_product": truth["hero_product"],
        "products": truth["catalog"],
        "competitors": truth["competitors"],
        "avatars": truth["avatars"],
        "guardrails": truth["banned_claims"],
        "content_types": list(CONTENT_TYPES),
        "refresh_candidates": refresh_pages,
        "assets": st.get("assets") or [],
        "providers": {
            "openai": bool(env.get("OPENAI_API_KEY")),
            "gemini": bool(env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")),
            "claude": _claude_plan_ready(),
        },
        "updated_at": st.get("updated_at"),
    }


def _score_content_asset(asset: dict, truth: dict) -> dict:
    title = str(asset.get("title") or "")
    md = str(asset.get("markdown") or "")
    html_s = str(asset.get("html") or "")
    kw = str(asset.get("target_keyword") or "").strip().lower()
    ans_sum = str(asset.get("answer_first_summary") or "")
    json_ld = asset.get("json_ld")
    links = asset.get("internal_links") or []

    # Check unicode em dashes across all text fields
    all_blobs = [title, asset.get("meta_title", ""), asset.get("meta_description", ""), md, html_s, ans_sum, json.dumps(json_ld or {})]
    for v in asset.get("variants") or []:
        all_blobs.append(json.dumps(v))
    em_count = sum(str(b).count(EM_DASH) for b in all_blobs)

    kw_tokens = [w for w in re.findall(r"[a-z0-9]+", kw) if len(w) >= 3]
    kw_in_title = bool(kw) and (kw in title.lower() or (len(kw_tokens) >= 2 and all(t in title.lower() for t in kw_tokens[:2])))
    h1_m = re.search(r"(?m)^#\s+(.+)$", md) or re.search(r"(?is)<h1[^>]*>(.*?)</h1>", html_s)
    h1_txt = h1_m.group(1).lower() if h1_m else title.lower()
    kw_in_h1 = bool(kw) and (kw in h1_txt or (len(kw_tokens) >= 2 and all(t in h1_txt for t in kw_tokens[:2])))
    intro = (ans_sum + " " + md[:450]).lower()
    kw_in_intro = bool(kw) and (kw in intro or (len(kw_tokens) >= 2 and all(t in intro for t in kw_tokens[:2])))

    ans_words = len(re.findall(r"\b\w+\b", ans_sum))
    answer_first_ok = ans_words >= 20

    schema_ok = False
    if isinstance(json_ld, dict) and json_ld.get("@type"):
        schema_ok = True
    elif isinstance(json_ld, list) and any(isinstance(x, dict) and x.get("@type") for x in json_ld):
        schema_ok = True

    combined_low = (title + " " + md + " " + html_s).lower()
    banned_hits = [b for b in truth["banned_claims"] if len(b) >= 4 and re.search(rf"\b{re.escape(b.lower())}\b", combined_low)]
    voice_ok = len(banned_hits) == 0

    checks = [
        {"label": "Zero Em Dashes", "passed": em_count == 0, "detail": f"{em_count} Unicode em dashes found"},
        {"label": "Answer-First AEO Block", "passed": answer_first_ok, "detail": f"{ans_words} words in lead summary"},
        {"label": "Valid JSON-LD Schema", "passed": schema_ok, "detail": "Structured @type present" if schema_ok else "Missing JSON-LD"},
        {"label": "Keyword in Title & H1", "passed": kw_in_title and kw_in_h1, "detail": f"Keyword='{kw or 'n/a'}'"},
        {"label": "Internal Brand Links", "passed": len(links) >= 1, "detail": f"{len(links)} internal links"},
        {"label": "Brand Guardrails Clean", "passed": voice_ok, "detail": "No banned claims" if voice_ok else f"Banned hits: {', '.join(banned_hits)}"},
    ]
    passed_cnt = sum(1 for c in checks if c["passed"])
    score = round((passed_cnt / len(checks)) * 100)
    return {
        "overall_score": score,
        "keyword_in_title": kw_in_title,
        "keyword_in_h1": kw_in_h1,
        "keyword_in_intro": kw_in_intro,
        "answer_first_present": answer_first_ok,
        "schema_valid": schema_ok,
        "internal_links_count": len(links),
        "brand_voice_compliant": voice_ok,
        "banned_hits": banned_hits,
        "em_dash_count": em_count,
        "checks": checks,
    }


def _md_to_html_body(md: str) -> str:
    lines = str(md or "").splitlines()
    out: list[str] = []
    in_ul = False
    in_tbl = False

    def _close_lists():
        nonlocal in_ul, in_tbl
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_tbl:
            out.append("</tbody></table>")
            in_tbl = False

    def _fmt_inline(s: str) -> str:
        esc = _html.escape(s)
        esc = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", esc)
        esc = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", lambda m: f'<a href="{m.group(2)}" rel="noopener">{m.group(1)}</a>', esc)
        return esc

    for raw in lines:
        ln = raw.strip()
        if not ln:
            _close_lists()
            continue
        if ln == "---":
            _close_lists()
            out.append("<hr/>")
            continue
        if ln.startswith("|") and ln.endswith("|"):
            if in_ul:
                out.append("</ul>")
                in_ul = False
            cells = [c.strip() for c in ln.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
                continue
            if not in_tbl:
                in_tbl = True
                out.append("<table><thead><tr>" + "".join(f"<th>{_fmt_inline(c)}</th>" for c in cells) + "</tr></thead><tbody>")
            else:
                out.append("<tr>" + "".join(f"<td>{_fmt_inline(c)}</td>" for c in cells) + "</tr>")
            continue
        if in_tbl:
            out.append("</tbody></table>")
            in_tbl = False
        if ln.startswith("### "):
            _close_lists()
            out.append(f"<h3>{_fmt_inline(ln[4:])}</h3>")
        elif ln.startswith("## "):
            _close_lists()
            out.append(f"<h2>{_fmt_inline(ln[3:])}</h2>")
        elif ln.startswith("# "):
            _close_lists()
            out.append(f"<h1>{_fmt_inline(ln[2:])}</h1>")
        elif ln.startswith("> "):
            _close_lists()
            out.append(f"<blockquote>{_fmt_inline(ln[2:])}</blockquote>")
        elif ln.startswith("- ") or ln.startswith("* "):
            if not in_ul:
                in_ul = True
                out.append("<ul>")
            out.append(f"<li>{_fmt_inline(ln[2:])}</li>")
        else:
            _close_lists()
            out.append(f"<p>{_fmt_inline(ln)}</p>")
    _close_lists()
    return "\n".join(out)


def _wrap_html_doc(title: str, body_html: str, json_ld, colors: list[dict]) -> str:
    accent = next((c["hex"] for c in colors if c.get("hex")), "#2541B2")
    ld_script = f'<script type="application/ld+json">\n{json.dumps(json_ld, ensure_ascii=False, indent=2)}\n</script>'
    return _clean_text(
        "<!doctype html>\n"
        "<html lang=\"en\">\n"
        "<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        f"<title>{_html.escape(title)}</title>\n"
        f"{ld_script}\n"
        "<style>\n"
        "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Inter,sans-serif;max-width:860px;margin:28px auto;padding:0 18px;color:#111318;background:#ffffff;line-height:1.6;font-size:15px}\n"
        f"h1{{font-size:26px;line-height:1.25;margin:0 0 12px;border-bottom:2px solid {accent};padding-bottom:10px}}\n"
        "h2{font-size:19px;margin:24px 0 8px}h3{font-size:16px;margin:18px 0 6px}\n"
        "blockquote{margin:14px 0;padding:12px 16px;background:#f4f6fb;border-left:4px solid " + accent + ";border-radius:6px}\n"
        "table{width:100%;border-collapse:collapse;margin:16px 0;font-size:14px}\n"
        "th,td{border:1px solid #e2e5ed;padding:9px 12px;text-align:left}th{background:#f7f8fa;font-weight:600}\n"
        f"a{{color:{accent};font-weight:500}}ul{{padding-left:20px}}li{{margin:5px 0}}\n"
        "</style>\n</head>\n<body>\n"
        f"{body_html}\n"
        "</body>\n</html>\n"
    )


def _build_free_tool_html(truth: dict, title: str, keyword: str, product: dict, json_ld) -> str:
    """Build a self-contained interactive HTML + JS recommendation & value calculator widget."""
    brand = truth["brand_name"]
    accent = next((c["hex"] for c in truth["colors"] if c.get("hex")), "#2541B2")
    catalog = truth["catalog"] or [product]
    from core.http_client import validate_href_scheme
    skus_json = json.dumps([
        {
            "name": _clean_text(p.get("name") or truth["hero_product"]),
            "price": _clean_text(p.get("price") or "See store"),
            "price_num": _parse_price_number(p.get("price") or "") or 1490,
            "features": _clean_text(p.get("key_features") or p.get("what_it_is") or ""),
            "benefit": _clean_text(p.get("core_benefit") or (truth["usps"][0] if truth["usps"] else "Built for daily reliability")),
            "who": _clean_text(p.get("who_buys") or "Daily users"),
            "url": validate_href_scheme(_clean_text(p.get("url") or truth["store_url"] or "#")),
        }
        for p in catalog[:6]
    ], ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
    ld_json = json.dumps(json_ld, ensure_ascii=False, indent=2).replace("<", "\\u003c").replace(">", "\\u003e")
    ld_script = f'<script type="application/ld+json">\n{ld_json}\n</script>'
    cur_sym = "Rs " if truth["currency"] == "INR" else (f"{truth['currency']} ")
    usps = truth["usps"][:3] or ["Durability & materials", "Daily convenience", "Value & longevity"]

    return _clean_text(
        "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        f"<title>{_html.escape(title)}</title>\n{ld_script}\n"
        "<style>\n"
        "*{box-sizing:border-box}body{margin:0;padding:20px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Inter,sans-serif;background:#f7f8fb;color:#111318}\n"
        ".ft-card{max-width:720px;margin:0 auto;background:#fff;border:1px solid #e2e5ed;border-radius:14px;padding:22px;box-shadow:0 6px 24px rgba(15,23,42,.06)}\n"
        f".ft-badge{{display:inline-block;padding:3px 10px;border-radius:999px;font-size:11px;font-weight:600;background:{accent}1a;color:{accent};margin-bottom:8px}}\n"
        "h1{margin:0 0 6px;font-size:21px;line-height:1.3}p.sub{margin:0 0 18px;font-size:13.5px;color:#555b66}\n"
        ".ft-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:16px}\n"
        "label.ft-f{display:grid;gap:5px;font-size:12px;font-weight:600;color:#373b44}\n"
        "select,input{height:36px;padding:0 10px;border:1px solid #d4d8e2;border-radius:8px;font:inherit;font-size:13.5px;background:#fff;color:#111318}\n"
        f"button.ft-btn{{height:38px;padding:0 18px;border:0;border-radius:8px;background:{accent};color:#fff;font-weight:600;font-size:13.5px;cursor:pointer}}\n"
        ".ft-res{margin-top:18px;padding:16px;border-radius:10px;background:#f4f6fb;border:1px solid #dde3f0;display:grid;gap:8px}\n"
        ".ft-res h2{margin:0;font-size:17px}.ft-kpis{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:6px}\n"
        ".ft-kpi{background:#fff;padding:10px;border-radius:8px;border:1px solid #e3e7f0}.ft-kpi small{display:block;font-size:11px;color:#666d7a}.ft-kpi b{font-size:15px}\n"
        f".ft-cta{{display:inline-block;margin-top:6px;padding:8px 14px;border-radius:8px;background:{accent};color:#fff;text-decoration:none;font-weight:600;font-size:13px;width:fit-content}}\n"
        "</style>\n</head>\n<body>\n"
        "<div class=\"ft-card\" id=\"aib-free-tool\">\n"
        f"  <span class=\"ft-badge\">{_html.escape(brand)} Interactive Finder</span>\n"
        f"  <h1>{_html.escape(title)}</h1>\n"
        f"  <p class=\"sub\">Compare {_html.escape(truth['category'])} options using verified {_html.escape(brand)} specs ({_html.escape(keyword)}).</p>\n"
        "  <div class=\"ft-grid\">\n"
        "    <label class=\"ft-f\"><span>Primary Priority</span>\n"
        "      <select id=\"ft-prio\">\n"
        + "".join(f"        <option value=\"{i}\">{_html.escape(u[:65])}</option>\n" for i, u in enumerate(usps))
        + "      </select>\n"
        "    </label>\n"
        "    <label class=\"ft-f\"><span>Days Used Per Week</span>\n"
        "      <input id=\"ft-days\" type=\"number\" min=\"1\" max=\"7\" value=\"5\">\n"
        "    </label>\n"
        "    <label class=\"ft-f\"><span>Planned Months of Use</span>\n"
        "      <input id=\"ft-months\" type=\"number\" min=\"3\" max=\"60\" value=\"12\">\n"
        "    </label>\n"
        "  </div>\n"
        "  <button type=\"button\" class=\"ft-btn\" id=\"ft-calc\">Calculate Best Match</button>\n"
        "  <div class=\"ft-res\" id=\"ft-out\" aria-live=\"polite\"></div>\n"
        "</div>\n"
        "<script>\n"
        "(function(){\n"
        f"  var SKUS = {skus_json};\n"
        f"  var CUR = {json.dumps(cur_sym)};\n"
        "  function runTool(){\n"
        "    var pIdx = parseInt(document.getElementById('ft-prio').value || '0', 10) || 0;\n"
        "    var days = Math.max(1, Math.min(7, parseInt(document.getElementById('ft-days').value || '5', 10) || 5));\n"
        "    var months = Math.max(1, Math.min(60, parseInt(document.getElementById('ft-months').value || '12', 10) || 12));\n"
        "    var sku = SKUS[pIdx % SKUS.length] || SKUS[0];\n"
        "    var uses = Math.round(days * 4.33 * months);\n"
        "    var perUse = uses > 0 ? (sku.price_num / uses) : sku.price_num;\n"
        "    var out = document.getElementById('ft-out');\n"
        "    function esc(s){return String(s||'').replace(/[&<>\"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c];});}\n"
        "    out.innerHTML = '<h2>Recommended Match: ' + esc(sku.name) + '</h2>' +\n"
        "      '<div style=\"font-size:13px;color:#373b44\">' + esc(sku.benefit) + ' (' + esc(sku.features) + ')</div>' +\n"
        "      '<div class=\"ft-kpis\">' +\n"
        "        '<div class=\"ft-kpi\"><small>Catalog Price</small><b>' + esc(sku.price) + '</b></div>' +\n"
        "        '<div class=\"ft-kpi\"><small>Total Uses</small><b>' + uses + 'x</b></div>' +\n"
        "        '<div class=\"ft-kpi\"><small>Cost Per Use</small><b>' + esc(CUR) + perUse.toFixed(2) + '</b></div>' +\n"
        "      '</div>' +\n"
        "      '<a class=\"ft-cta\" href=\"' + esc(sku.url) + '\" target=\"_blank\" rel=\"noopener\">View ' + esc(sku.name) + '</a>';\n"
        "  }\n"
        "  document.getElementById('ft-calc').addEventListener('click', runTool);\n"
        "  document.getElementById('ft-prio').addEventListener('change', runTool);\n"
        "  document.getElementById('ft-days').addEventListener('input', runTool);\n"
        "  document.getElementById('ft-months').addEventListener('input', runTool);\n"
        "  runTool();\n"
        "})();\n"
        "</script>\n</body>\n</html>\n"
    )


# ------------------------------------------------------------------ AI writes, the Brand Brain checks (2 Dec 2026)

_SEO_JOB_BRIEFS: dict[str, str] = {
    "blog_post": "A helpful article that fully answers the search below. Teach first and sell second: bring in the "
                 "brand's products only where they truly help the reader.",
    "comparison": "An honest comparison of the brand's product and the named competitor, for people choosing between "
                  "them. Use only the competitor facts given. Say plainly who the competitor suits better.",
    "alternatives": "A list article for people looking for alternatives to the named competitor. Explain what to look "
                    "for, then where the brand's product fits. Do not name or invent other brands.",
    "buying_guide": "A buying guide: what to check before buying, mistakes to avoid, and which of the brand's products "
                    "fits which buyer.",
    "free_tool": "The title, intro and explainer text around a free cost-per-use calculator on the brand's site. The "
                 "calculator is already built: it divides each product's price by how often you use it. Explain how "
                 "to use it and how to read the result. Do not write code.",
    "programmatic_batch": "A set of short landing pages, one for each product and buyer pair listed below, plus a short "
                          "index page that introduces the set.",
    "collection_copy_faq": "Collection page copy for the brand's main collection: a short intro, what is in it, how to "
                           "choose, and an FAQ.",
    "page_refresh": "A refreshed version of an existing page on the brand's site. Fix the problems the site audit "
                    "found and bring the page up to date.",
}

_SEO_SCHEMA = """{
  "title": "page title and H1, max 65 characters, holds the search keyword",
  "meta_title": "max 60 characters",
  "meta_description": "max 155 characters",
  "answer_first_summary": "40 to 70 words that settle the search on their own; holds the keyword",
  "sections": [{"heading": "your own H2", "body": "markdown: short paragraphs, lists or a table"}],
  "faq": [{"question": "a question real buyers ask", "answer": "2 to 3 sentences"}]
}"""

_SEO_VARIANTS_SCHEMA = """,
  "variants": [{"product": "exact product name from FACTS", "use_case": "the buyer from the pair list",
                "title": "max 65 characters", "answer_first_summary": "30 to 50 words",
                "faq": [{"question": "...", "answer": "..."}]}]"""


def _split_claims(items) -> list[str]:
    """Banned-claim notes as short phrases the hard check can match ("unbreakable or miracle insulation" -> two)."""
    out: list[str] = []
    for raw in items or []:
        for part in re.split(r"\s+or\s+|[,;/]", _clean_text(raw)):
            p = part.strip().strip(".\"'*").strip()
            if len(p) >= 4 and p.lower() not in [x.lower() for x in out]:
                out.append(p)
    return out


def _ai_writer_from_caller(ai_caller):
    """Older callers and tests pass ai_caller(prompt) -> dict | str. ai_writer wants writer(system, prompt) -> str."""
    if ai_caller is None:
        return None

    def _writer(_system: str, prompt: str) -> str:
        res = ai_caller(prompt)
        if isinstance(res, (dict, list)):
            return json.dumps(res, ensure_ascii=False)
        txt = str(res or "")
        if txt.strip() and not isinstance(ai_writer.parse_json(txt), dict):
            return json.dumps({"markdown": txt}, ensure_ascii=False)
        return txt

    return _writer


def _seo_product_fact(p: dict) -> dict:
    keys = ("name", "price", "url", "what_it_is", "key_features", "core_benefit", "who_buys")
    return {k: _clean_text(p.get(k)) for k in keys if _clean_text(p.get(k))}


def _seo_facts(truth: dict, prod: dict, comp_obj: dict, *, ctype: str, kw: str, topic: str, target_url: str,
               reasons: str, internal_links: list[dict], pairs: list[str], year_now: int) -> dict:
    """The Brand Brain as facts only: what the article may state. No taglines, no past ad lines."""
    buyers = []
    for av in (truth.get("avatars") or [])[:3]:
        buyers.append({
            "name": _clean_text(av.get("name")),
            "who": _clean_text(av.get("role")),
            "pains": [_clean_text(x) for x in (av.get("pain_points") or [])][:4],
            "wants": _clean_text(av.get("emotional_driver")),
            "worries_and_answers": [
                {"worry": _clean_text(o.get("objection")), "answer": _clean_text(o.get("rebuttal"))}
                for o in (av.get("objections") or [])[:3] if isinstance(o, dict)
            ],
            "real_customer_words": [_clean_text(q) for q in (av.get("quotes") or [])][:4],
        })
    comps = [
        {k: v for k, v in c.items() if k in ("name", "positioning", "price_range", "strengths", "gap") and v}
        for c in (truth.get("competitors") or [])[:4]
    ]
    if ctype in ("comparison", "alternatives") and comp_obj.get("name") and comp_obj["name"] not in [c.get("name") for c in comps]:
        comps.insert(0, {k: v for k, v in comp_obj.items() if k in ("name", "positioning", "price_range", "strengths", "gap") and v})
    policies = [t for t in (truth.get("policy_texts") or [])
                if t and not re.match(r"(?i)^\s*(never|avoid|don't|do not|always|must)\b", t)]
    cod = truth.get("cod_allowed")
    return {
        "brand": truth["brand_name"],
        "store_url": truth["store_url"],
        "category": truth["category"],
        "currency": truth["currency"],
        "price_range": truth["price_range"],
        "brand_story": truth.get("elevator_pitch") or truth.get("story") or "",
        "focus_product": _seo_product_fact(prod),
        "all_products": [_seo_product_fact(p) for p in (truth.get("catalog") or [])[:12]],
        "product_claims": truth.get("usps") or [],
        "approved_offers": truth.get("offers") or [],
        "policies_and_promises": policies[:10],
        "cash_on_delivery": "" if cod is None else ("available" if cod else "not available, prepaid only"),
        "buyers": buyers,
        "competitors": comps,
        "internal_links": [{"anchor": lk["anchor"], "url": lk["url"]} for lk in internal_links],
        "search_keyword": kw,
        "topic_from_owner": topic,
        "page_to_refresh": target_url if ctype == "page_refresh" else "",
        "audit_problems": reasons if ctype == "page_refresh" else "",
        "product_and_buyer_pairs": pairs,
        "year": year_now,
    }


def _seo_ai_draft(root: Path, *, ctype: str, kw: str, comp_name: str, facts: dict, truth: dict, writer=None,
                  checker=None) -> dict:
    """One AI draft of the whole asset, checked against the Brand Brain. Lines still wrong after one repair are taken
    out (ai_writer.drop_open) and listed in notes."""
    v = truth.get("voice") or {}
    voice = {"personality": v.get("personality") or "", "writes_like": v.get("writes_like") or "",
             "do": v.get("dos") or [], "do_not": v.get("donts") or []}
    banned = _split_claims(truth.get("banned_claims") or [])
    brief_parts = [
        _SEO_JOB_BRIEFS.get(ctype, _SEO_JOB_BRIEFS["blog_post"]),
        f"Search keyword: {kw}.",
        f"Competitor: {comp_name}." if ctype in ("comparison", "alternatives") and comp_name else "",
        f"Product and buyer pairs: {'; '.join(facts.get('product_and_buyer_pairs') or [])}." if ctype == "programmatic_batch" else "",
        f"Page to refresh: {facts.get('page_to_refresh')}. Audit problems: {facts.get('audit_problems')}." if ctype == "page_refresh" else "",
        f"The owner's topic or angle: {facts.get('topic_from_owner')}." if facts.get("topic_from_owner") else "",
        "Choose the outline yourself: the sections, their order and their headings. Put the keyword in the title and "
        "the first answer. Link to the brand's pages only with the links in internal_links, as markdown links. "
        "Write 3 to 5 FAQ pairs. Plain English a 14 year old can read. Prices only as FACTS give them.",
    ]
    schema = _SEO_SCHEMA[:-2] + (_SEO_VARIANTS_SCHEMA if ctype == "programmatic_batch" else "") + "\n}"
    res = ai_writer.write_checked(
        root,
        job=f"SEO and AI-search page: {ctype.replace('_', ' ')}",
        brief="\n".join(p for p in brief_parts if p),
        facts=facts,
        voice=voice,
        schema=schema,
        offer_ok=bool(facts.get("approved_offers")),
        banned_claims=banned,
        writer=writer,
        checker=checker,
        max_tokens=8000,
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


def _fit_words(text: str, limit: int) -> str:
    s = _clean_text(text)
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut or s[:limit]


def _seo_ai_variants(raw, catalog: list[dict], notes: list[str]) -> list[dict]:
    """AI landing pages for the programmatic pack. A page must name a real product from the catalog; the spec row
    comes from the facts, never from the model."""
    by_name = {str(p.get("name") or "").lower(): p for p in catalog if p.get("name")}
    out: list[dict] = []
    skipped = 0
    for v in raw or []:
        if not isinstance(v, dict):
            continue
        asked = _clean_text(v.get("product")).lower()
        p = by_name.get(asked) or next(
            (x for n, x in by_name.items() if asked and (asked in n or n in asked)), None)
        uc = _clean_text(v.get("use_case"))
        t = _clean_text(v.get("title"))
        s = _clean_text(v.get("answer_first_summary"))
        if not (p and uc and t and s):
            skipped += 1
            continue
        faq = [
            {"question": _clean_text(f.get("question")), "answer": _clean_text(f.get("answer"))}
            for f in (v.get("faq") or []) if isinstance(f, dict)
        ]
        faq = [f for f in faq if f["question"] and f["answer"]]
        out.append({
            "title": t,
            "slug": _safe_slug(f"{p['name']}-{uc}"),
            "h1": t,
            "target_keyword": f"{p['name']} for {uc}".lower(),
            "answer_first_summary": s,
            "product": p["name"],
            "use_case": uc,
            "specs_row": f"{p.get('price') or 'See store'} | {p.get('key_features') or p.get('what_it_is') or ''}",
            "faq": faq,
            "json_ld": {
                "@context": "https://schema.org",
                "@type": "FAQPage",
                "mainEntity": [
                    {"@type": "Question", "name": f["question"], "acceptedAnswer": {"@type": "Answer", "text": f["answer"]}}
                    for f in faq
                ],
            },
            "copy_source": "ai",
        })
    if skipped:
        notes.append(f"{skipped} AI landing page(s) were left out: they named no real product or lost a line to the "
                     "Brand Brain check.")
    return out


def generate_content_asset(
    root: Path,
    content_type: str,
    topic: str = "",
    target_keyword: str = "",
    competitor: str = "",
    product: str = "",
    target_url: str = "",
    use_ai: bool = True,
    ai_caller=None,
    checker=None,
) -> dict:
    """Generate an SEO/AEO article, comparison, free interactive tool, or programmatic pack.

    The owner's copywriting model writes the words and picks the outline (ai_writer); the Brand Brain only supplies
    facts and voice notes for the check. The fact-only template below is the labelled fallback when no model answers.
    ai_caller(prompt) is the older test hook and is mapped onto the writer; checker(system, prompt) fakes brand_check."""
    root = Path(root)
    reasons_txt = ""
    ctype = CONTENT_TYPE_ALIASES.get(str(content_type or "blog_post").strip().lower(), str(content_type or "blog_post").strip().lower())
    if ctype not in CONTENT_TYPES:
        raise ValueError(f"Unsupported content_type '{content_type}'. Choose one of: {', '.join(CONTENT_TYPES)}")

    truth = _brand_truth(root)
    brand = truth["brand_name"]
    store = truth["store_url"] or "https://example.com"
    catalog = truth["catalog"]

    # Pick product
    prod = catalog[0] if catalog else {
        "name": truth["hero_product"],
        "price": truth["price_range"] or "See store",
        "url": store,
        "what_it_is": truth["category"],
        "key_features": "; ".join(truth["usps"][:2]),
        "core_benefit": truth["usps"][0] if truth["usps"] else "Built for daily reliability",
        "who_buys": (truth["avatars"][0]["name"] if truth["avatars"] else "Core buyers"),
    }
    if product:
        pl = product.strip().lower()
        hit = next((p for p in catalog if pl == p["name"].lower() or pl in p["name"].lower()), None)
        if hit:
            prod = hit
        else:
            prod = {**prod, "name": _clean_text(product)}

    # Pick competitor
    comp_obj = truth["competitors"][0] if truth["competitors"] else {
        "name": "Generic Market Alternatives",
        "positioning": "Mass-market retail options",
        "price_range": "Varies",
        "strengths": "Wide marketplace availability",
        "gap": truth["usps"][0] if truth["usps"] else "Consistent build quality and verified specs",
    }
    if competitor:
        cl = competitor.strip().lower()
        hit_c = next((c for c in truth["competitors"] if cl == c["name"].lower() or cl in c["name"].lower()), None)
        comp_obj = hit_c or {**comp_obj, "name": _clean_text(competitor)}

    av = truth["avatars"][0] if truth["avatars"] else {"name": "Daily Buyers", "pain_points": [f"inconsistent {truth['category']}"], "objections": []}
    pain = _clean_text((av.get("pain_points") or [f"choosing reliable {truth['category']}"])[0])
    usps = truth["usps"] or ["Verified build quality", "Transparent specifications"]
    year_now = datetime.now().year

    # Internal links grounded in Brand Brain catalog
    internal_links: list[dict] = []
    for p in catalog[:4]:
        if p.get("url"):
            internal_links.append({"anchor": p["name"], "url": p["url"], "type": "product"})
    internal_links.append({"anchor": f"Shop {truth['category'].title()}", "url": f"{store}/collections/all", "type": "collection"})

    variants: list[dict] = []
    faq_pairs: list[tuple[str, str]] = []

    for obj in (av.get("objections") or [])[:2]:
        if obj.get("objection") and obj.get("rebuttal"):
            faq_pairs.append((_clean_text(obj["objection"]), _clean_text(obj["rebuttal"])))
    faq_pairs.append((
        f"What is the price of {prod['name']}?",
        f"{prod['name']} is listed at {prod.get('price') or 'official catalog pricing'} on {brand} ({prod.get('url') or store}).",
    ))
    faq_pairs.append((
        f"Who is {prod['name']} built for?",
        f"It is built for {prod.get('who_buys') or av.get('name', 'daily buyers')} looking for {prod.get('core_benefit') or usps[0]}.",
    ))

    clean_topic = _clean_text(topic)
    kw = _clean_text(target_keyword)

    if ctype == "comparison":
        kw = kw or f"{brand} vs {comp_obj['name']}"
        title = clean_topic or f"{brand} vs {comp_obj['name']}: Spec-by-Spec Buyer Comparison ({year_now})"
        ans_sum = (
            f"{brand} is the better fit if you prioritize {usps[0].lower()} and verified {prod.get('key_features') or truth['category']}, "
            f"whereas {comp_obj['name']} focuses on {comp_obj.get('positioning') or 'broad baseline availability'}. "
            f"{prod['name']} is priced at {prod.get('price') or 'catalog rates'} with direct storefront support."
        )
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            "## Side-by-Side Comparison",
            "",
            f"| Dimension | {brand} ({prod['name']}) | {comp_obj['name']} |",
            "|---|---|---|",
            f"| Price | {prod.get('price') or 'See store'} | {comp_obj.get('price_range') or 'Varies'} |",
            f"| Core Positioning | {prod.get('positioning_angle') or usps[0]} | {comp_obj.get('positioning') or 'Standard retail'} |",
            f"| Key Strength | {prod.get('key_features') or usps[0]} | {comp_obj.get('strengths') or 'Marketplace reach'} |",
            f"| Key Gap | Direct D2C specs & guarantee | {comp_obj.get('gap') or 'Less transparent specs'} |",
            "",
            f"## Why Buyers Choose {brand}",
            "",
            *[f"- {u}" for u in usps[:4]],
            "",
            f"## When {comp_obj['name']} Makes Sense",
            "",
            f"- Buyers prioritizing {comp_obj.get('strengths') or 'entry-level marketplace options'} over {usps[0].lower()}.",
            "",
            "## Frequently Asked Questions",
            "",
            *[f"### {q}\n{a}\n" for q, a in faq_pairs],
            "## Explore Next",
            "",
            *[f"- [{lk['anchor']}]({lk['url']})" for lk in internal_links],
        ])
    elif ctype == "alternatives":
        kw = kw or f"best {comp_obj['name']} alternatives"
        title = clean_topic or f"Best {comp_obj['name']} Alternatives for {av.get('name', 'Daily Buyers')} ({year_now})"
        ans_sum = (
            f"Buyers searching for {kw} typically want to solve {pain.lower()}. "
            f"{brand} ({prod['name']}, {prod.get('price') or 'catalog pricing'}) leads this list because of {usps[0].lower()}."
        )
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            f"## 1. {brand} ({prod['name']}) - Top Overall Pick",
            "",
            f"- **Price**: {prod.get('price') or 'See store'}",
            f"- **Best For**: {prod.get('who_buys') or av.get('name', 'Everyday buyers')}",
            f"- **Key Features**: {prod.get('key_features') or usps[0]}",
            f"- **Why It Wins**: {comp_obj.get('gap') or prod.get('core_benefit')}",
            "",
            "## Comparison Criteria Checklist",
            "",
            *[f"- {u}" for u in usps[:4]],
            "",
            "## Frequently Asked Questions",
            "",
            *[f"### {q}\n{a}\n" for q, a in faq_pairs],
            "## Related Links",
            "",
            *[f"- [{lk['anchor']}]({lk['url']})" for lk in internal_links],
        ])
    elif ctype == "buying_guide":
        noun = _generic_product_noun(truth)
        kw = kw or f"{noun} buying guide"
        title = clean_topic or f"The Practical {noun.title()} Buying & Styling Guide ({year_now})"
        ans_sum = (
            f"To choose the right {noun} without running into {pain.lower()}, verify three things before ordering: "
            f"{'; '.join(usps[:2])}, transparent pricing ({truth['price_range'] or prod.get('price')}), and clear return protection."
        )
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            "## What Actually Matters in Daily Use",
            "",
            *[f"1. **{u}**: Look for explicit specs rather than vague marketing claims." for u in usps[:4]],
            "",
            f"## Top {brand} Options by Use Case",
            "",
            "| Product | Price | Best For | Key Specs |",
            "|---|---|---|---|",
            *[f"| [{p['name']}]({p.get('url') or store}) | {p.get('price') or 'See store'} | {p.get('who_buys') or 'Daily buyers'} | {p.get('key_features') or p.get('what_it_is')} |" for p in (catalog[:5] or [prod])],
            "",
            "## Frequently Asked Questions",
            "",
            *[f"### {q}\n{a}\n" for q, a in faq_pairs],
        ])
    elif ctype == "free_tool":
        noun = _generic_product_noun(truth)
        kw = kw or f"{noun} cost per use calculator"
        title = clean_topic or f"{brand} {noun.title()} Match & Cost-Per-Use Calculator"
        ans_sum = (
            f"Use this interactive {kw} to match your primary daily priority with the right {brand} SKU "
            f"and calculate exact cost per use across your routine."
        )
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            "## How This Interactive Calculator Works",
            "",
            f"- Compares active {brand} SKUs ({', '.join(p['name'] for p in (catalog[:4] or [prod]))}) against your usage frequency.",
            f"- Computes real cost per use in {truth['currency']} with zero signup required.",
            "",
            "## Frequently Asked Questions",
            "",
            *[f"### {q}\n{a}\n" for q, a in faq_pairs],
        ])
    elif ctype == "programmatic_batch":
        kw = kw or f"{_generic_product_noun(truth)} for {av.get('name', 'daily use').lower()}"
        title = clean_topic or f"{brand} Programmatic SEO Pack: SKUs x Buyer Use-Cases ({year_now})"
        use_cases = [
            _clean_text(av.get("name") or "Daily Commute") for av in truth["avatars"][:3]
        ] or ["Daily Use", "Work & Travel", "Thoughtful Gifting"]
        if len(use_cases) < 3:
            use_cases.extend([x for x in ("Daily Use", "Travel & Work", "Gifting") if x not in use_cases])
        use_cases = use_cases[:3]
        skus = (catalog[:4] or [prod])
        for s_item in skus:
            for uc in use_cases:
                v_kw = f"{s_item['name']} for {uc}".lower()
                v_title = f"{s_item['name']} for {uc}: Specs, Pricing & Fit ({year_now})"
                v_slug = _safe_slug(f"{s_item['name']}-{uc}")
                v_sum = (
                    f"{s_item['name']} ({s_item.get('price') or 'catalog price'}) is built for {uc} "
                    f"buyers needing {s_item.get('core_benefit') or usps[0]}."
                )
                v_faq = [
                    {"question": f"Is {s_item['name']} good for {uc}?", "answer": v_sum},
                    {"question": f"What features does {s_item['name']} include?", "answer": s_item.get("key_features") or s_item.get("what_it_is") or usps[0]},
                ]
                v_ld = {
                    "@context": "https://schema.org",
                    "@type": "FAQPage",
                    "mainEntity": [
                        {"@type": "Question", "name": q["question"], "acceptedAnswer": {"@type": "Answer", "text": q["answer"]}}
                        for q in v_faq
                    ],
                }
                variants.append({
                    "title": v_title,
                    "slug": v_slug,
                    "h1": v_title,
                    "target_keyword": v_kw,
                    "answer_first_summary": v_sum,
                    "product": s_item["name"],
                    "use_case": uc,
                    "specs_row": f"{s_item.get('price') or 'See store'} | {s_item.get('key_features') or usps[0]}",
                    "faq": v_faq,
                    "json_ld": v_ld,
                })
        ans_sum = f"Structured programmatic SEO batch generating {len(variants)} unique landing page specs across {len(skus)} SKUs and {len(use_cases)} buyer intents for {kw}."
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            f"## Programmatic Matrix ({len(variants)} Variants)",
            "",
            "| Variant Title | Target Keyword | SKU | Use Case | Answer-First Summary |",
            "|---|---|---|---|---|",
            *[f"| {v['title']} | {v['target_keyword']} | {v['product']} | {v['use_case']} | {v['answer_first_summary']} |" for v in variants],
            "",
            "## Explore Catalog",
            "",
            *[f"- [{lk['anchor']}]({lk['url']})" for lk in internal_links],
        ])
    elif ctype == "collection_copy_faq":
        kw = kw or f"{truth['category']} collection"
        title = clean_topic or f"{brand} {truth['category'].title()} Collection: Built for {av.get('name', 'Everyday Use')}"
        ans_sum = (
            f"Explore {brand}'s curated {kw} featuring {prod['name']} ({prod.get('price') or 'official pricing'}). "
            f"Every item is backed by {usps[0].lower()}."
        )
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            "## Collection Highlights",
            "",
            *[f"- **[{p['name']}]({p.get('url') or store})** ({p.get('price') or 'See store'}): {p.get('what_it_is') or p.get('core_benefit')}" for p in (catalog[:6] or [prod])],
            "",
            "## Frequently Asked Questions",
            "",
            *[f"### {q}\n{a}\n" for q, a in faq_pairs],
        ])
    elif ctype == "page_refresh":
        aud = _load_audit_state(root).get("latest") or {}
        matched_page = next((p for p in (aud.get("pages") or []) if target_url and p.get("url") == target_url), None)
        reasons_txt = "; ".join(matched_page.get("refresh_reasons") or []) if matched_page else "thin or outdated copy"
        kw = kw or f"{prod['name']} guide"
        title = clean_topic or f"Refreshed Guide: {matched_page.get('title') if matched_page and matched_page.get('title') else prod['name']} ({year_now})"
        ans_sum = (
            f"Updated {year_now} answer for {kw}: {prod['name']} ({prod.get('price') or 'official price'}) solves {pain.lower()} "
            f"with {prod.get('key_features') or usps[0]}. Diagnosed audit flags resolved: {reasons_txt}."
        )
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            f"## What Changed in This {year_now} Refresh",
            "",
            f"- **Target URL**: {target_url or prod.get('url') or store}",
            f"- **Resolved Audit Gaps**: {reasons_txt}",
            f"- **Verified Product Truth**: {prod['name']} at {prod.get('price') or 'catalog price'} ({prod.get('key_features') or usps[0]})",
            "",
            "## Detailed Breakdown",
            "",
            *[f"- {u}" for u in usps[:4]],
            "",
            "## Frequently Asked Questions",
            "",
            *[f"### {q}\n{a}\n" for q, a in faq_pairs],
            "## Internal Links",
            "",
            *[f"- [{lk['anchor']}]({lk['url']})" for lk in internal_links],
        ])
    else:  # blog_post
        kw = kw or clean_topic or f"how to solve {pain[:50].lower()}"
        title = clean_topic or f"How to Solve {pain[:56]}: Evidence-Backed Guide ({year_now})"
        ans_sum = (
            f"Solving {pain.lower()} starts with {usps[0].lower()}. "
            f"In our {brand} product guide ({kw}), we break down the exact specs that matter and how {prod['name']} ({prod.get('price') or 'official store'}) compares."
        )
        md = "\n".join([
            f"# {title}",
            "",
            f"> **Quick Answer ({kw})**: {ans_sum}",
            "",
            f"## Why {pain[:60]} Happens",
            "",
            f"Most buyers run into trouble when generic options skip {usps[0].lower()}. Checking exact specs upfront saves both time and replacement cost.",
            "",
            "## Key Criteria to Verify",
            "",
            *[f"- **{u}**" for u in usps[:4]],
            "",
            f"## How {prod['name']} Approaches This",
            "",
            f"- **What it is**: {prod.get('what_it_is') or prod['name']}",
            f"- **Key features**: {prod.get('key_features') or usps[0]}",
            f"- **Price**: {prod.get('price') or 'See store'} ([View SKU]({prod.get('url') or store}))",
            "",
            "## Frequently Asked Questions",
            "",
            *[f"### {q}\n{a}\n" for q, a in faq_pairs],
        ])

    # The words: the owner's copywriting model writes them and picks the outline. Everything above is the
    # fact-only template, used only when no model answers (labelled in copy_source and copy_notes).
    copy_source, copy_model, brand_check = "template", "", None
    copy_notes: list[str] = []
    template_reason = "AI writing was switched off for this draft"
    meta_title_ai = meta_desc_ai = ""
    if use_ai:
        pairs = [f"{v['product']} for {v['use_case']}" for v in variants] if ctype == "programmatic_batch" else []
        facts = _seo_facts(
            truth, prod, comp_obj, ctype=ctype, kw=kw, topic=clean_topic, target_url=_clean_text(target_url),
            reasons=reasons_txt, internal_links=internal_links, pairs=pairs, year_now=year_now,
        )
        ai_res = _seo_ai_draft(
            root, ctype=ctype, kw=kw, comp_name=comp_obj.get("name") or "", facts=facts, truth=truth,
            writer=_ai_writer_from_caller(ai_caller), checker=checker,
        )
        template_reason = ai_res.get("error") or ""
        if ai_res.get("ok"):
            d = ai_res["data"]
            copy_notes.extend(ai_res["notes"])
            sections: list[tuple[str, str]] = []
            for s in d.get("sections") or []:
                if isinstance(s, dict):
                    hd = _clean_text(s.get("heading")).lstrip("#").strip()
                    bd = _clean_text(s.get("body"))
                    if hd and bd:
                        sections.append((hd, bd))
            body_md = _clean_text(d.get("markdown")) if isinstance(d.get("markdown"), str) else ""
            if not sections and not body_md:
                template_reason = "every AI section was taken out by the Brand Brain check"
            else:
                copy_source, copy_model, brand_check = "ai", ai_res["model"], ai_res["brand_check"]
                new_title = _clean_text(d.get("title")).lstrip("#").strip()
                if new_title:
                    title = _fit_words(new_title, 90)
                else:
                    copy_notes.append("The AI title was taken out, so the page keeps the template title.")
                new_sum = _clean_text(d.get("answer_first_summary"))
                if new_sum:
                    ans_sum = new_sum
                else:
                    copy_notes.append("The AI short answer was taken out, so the page keeps the template answer.")
                ai_faq = [
                    (_clean_text(f.get("question")), _clean_text(f.get("answer")))
                    for f in (d.get("faq") or []) if isinstance(f, dict)
                ]
                ai_faq = [(q, a) for q, a in ai_faq if q and a]
                if ai_faq:
                    faq_pairs = ai_faq
                meta_title_ai = _clean_text(d.get("meta_title"))
                meta_desc_ai = _clean_text(d.get("meta_description"))
                if ctype == "programmatic_batch":
                    ai_vars = _seo_ai_variants(d.get("variants"), catalog, copy_notes)
                    if ai_vars:
                        variants = ai_vars
                        ans_sum = ans_sum if new_sum else (
                            f"{len(variants)} landing pages for {kw}, one for each product and buyer pair.")
                    else:
                        copy_notes.append("No AI landing page passed the check, so the pages in this pack come from "
                                          "the fact-only template.")
                if sections:
                    parts = [f"# {title}", "", f"**Quick answer ({kw}):** {ans_sum}", ""]
                    for hd, bd in sections:
                        parts += [f"## {hd}", "", bd, ""]
                    if ctype == "programmatic_batch":
                        parts += [
                            f"## Pages in This Pack ({len(variants)})", "",
                            "| Page title | Target keyword | Product | Buyer |", "|---|---|---|---|",
                            *[f"| {v['title']} | {v['target_keyword']} | {v['product']} | {v['use_case']} |" for v in variants],
                            "",
                        ]
                    if faq_pairs:
                        parts += ["## Frequently Asked Questions", "", *[f"### {q}\n{a}\n" for q, a in faq_pairs]]
                    joined = "\n".join(parts)
                    missing = [lk for lk in internal_links if lk["url"] not in joined]
                    if missing:
                        parts += ["## Explore Next", "", *[f"- [{lk['anchor']}]({lk['url']})" for lk in missing]]
                    md = "\n".join(parts).strip() + "\n"
                else:
                    md = body_md if body_md.lstrip().startswith("# ") else f"# {title}\n\n{body_md}"
    if copy_source == "template":
        copy_notes.insert(0, f"Written from the fact-only template, not by AI ({template_reason or 'no model answered'}). "
                             "Read it closely before you publish.")

    # Structured JSON-LD
    faq_ld = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": _clean_text(q), "acceptedAnswer": {"@type": "Answer", "text": _clean_text(a)}}
            for q, a in faq_pairs
        ],
    }
    if ctype == "free_tool":
        primary_ld = {
            "@context": "https://schema.org",
            "@type": "SoftwareApplication",
            "name": title,
            "applicationCategory": "UtilitiesApplication",
            "operatingSystem": "Web",
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": truth["currency"]},
            "publisher": {"@type": "Organization", "name": brand, "url": store},
        }
        json_ld = [primary_ld, faq_ld]
    elif ctype == "collection_copy_faq":
        primary_ld = {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": title,
            "description": _clean_text(ans_sum),
            "url": f"{store}/collections/all",
        }
        json_ld = [primary_ld, faq_ld]
    elif ctype == "programmatic_batch":
        json_ld = [
            {
                "@context": "https://schema.org",
                "@type": "ItemList",
                "name": title,
                "numberOfItems": len(variants),
                "itemListElement": [
                    {"@type": "ListItem", "position": i + 1, "name": v["title"]}
                    for i, v in enumerate(variants)
                ],
            },
            faq_ld,
        ]
    else:
        primary_ld = {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": title,
            "description": _clean_text(ans_sum),
            "author": {"@type": "Organization", "name": brand},
            "publisher": {"@type": "Organization", "name": brand, "url": store},
            "dateModified": date.today().isoformat(),
        }
        json_ld = [primary_ld, faq_ld]

    meta_title = _clean_text(f"{title[:58]} | {brand}")[:70]
    meta_desc = _clean_text(ans_sum)[:158]
    # Search result limits are platform rules: the AI's lines are cut at a word break when too long, and we say so.
    if meta_title_ai:
        meta_title = _fit_words(meta_title_ai, 60)
        if len(meta_title_ai) > 60:
            copy_notes.append(f"The AI meta title was {len(meta_title_ai)} characters, so it was cut to fit 60.")
    if meta_desc_ai:
        meta_desc = _fit_words(meta_desc_ai, 158)
        if len(meta_desc_ai) > 158:
            copy_notes.append(f"The AI meta description was {len(meta_desc_ai)} characters, so it was cut to fit 158.")

    if ctype == "free_tool":
        html_doc = _build_free_tool_html(truth, title, kw, prod, json_ld)
    else:
        html_doc = _wrap_html_doc(title, _md_to_html_body(md), json_ld, truth["colors"])

    asset = _clean_obj({
        "id": _new_id("cnt"),
        "content_type": ctype,
        "title": _clean_text(title),
        "slug": _safe_slug(title, ctype),
        "target_keyword": kw,
        "meta_title": meta_title,
        "meta_description": meta_desc,
        "topic": clean_topic,
        "product": prod["name"],
        "competitor": comp_obj["name"] if ctype in ("comparison", "alternatives") else _clean_text(competitor),
        "target_url": _clean_text(target_url),
        "answer_first_summary": _clean_text(ans_sum),
        "markdown": _clean_text(md),
        "html": html_doc,
        "json_ld": json_ld,
        "variants": variants,
        "internal_links": internal_links,
        "brain_hash": truth["brain_hash"],
        "copy_source": copy_source,
        "copy_model": copy_model,
        "copy_notes": copy_notes,
        "brand_check": brand_check,
        "status": "draft",
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    })
    asset["quality_scorecard"] = _score_content_asset(asset, truth)

    st = _load_content_state(root)
    st["assets"] = [asset, *(st.get("assets") or [])][:60]
    _save_content_state(root, st)

    return {"ok": True, "asset": asset}


def save_content_asset(root: Path, asset_id: str, patch: dict) -> dict:
    """Save user edits to a content asset, strip em dashes, and recompute quality scorecard."""
    root = Path(root)
    patch = dict(patch or {})
    truth = _brand_truth(root)
    st = _load_content_state(root)
    assets = list(st.get("assets") or [])
    rec = next((a for a in assets if a.get("id") == asset_id), None)
    if not rec:
        raise ValueError(f"Content asset '{asset_id}' not found")

    for fld in ("title", "meta_title", "meta_description", "target_keyword", "answer_first_summary", "markdown", "html"):
        if fld in patch and patch[fld] is not None:
            rec[fld] = _clean_text(patch[fld])

    if "status" in patch and patch["status"] is not None:
        st_val = str(patch["status"]).strip().lower()
        if st_val not in ("draft", "reviewed", "ready"):
            raise ValueError("Content status must be draft, reviewed, or ready")
        rec["status"] = st_val

    if "markdown" in patch and "html" not in patch and rec.get("content_type") != "free_tool":
        rec["html"] = _wrap_html_doc(rec["title"], _md_to_html_body(rec["markdown"]), rec.get("json_ld") or {}, truth["colors"])

    if "title" in patch and not patch.get("slug"):
        rec["slug"] = _safe_slug(rec["title"], rec.get("content_type") or "asset")

    rec["updated_at"] = _now_iso()
    rec["quality_scorecard"] = _score_content_asset(rec, truth)
    st["assets"] = assets
    _save_content_state(root, st)
    return {"ok": True, "asset": rec}


def export_content_asset(root: Path, asset_id: str, fmt: str = "html") -> tuple[bytes, str, str]:
    """Export content asset as HTML, Markdown, or Shopify Blog JSON."""
    root = Path(root)
    st = _load_content_state(root)
    rec = next((a for a in (st.get("assets") or []) if a.get("id") == asset_id), None)
    if not rec:
        raise ValueError(f"Content asset '{asset_id}' not found")

    f = str(fmt or "html").strip().lower()
    if f == "json":
        f = "shopify_json"
    if f not in ("html", "md", "shopify_json"):
        raise ValueError("Invalid format; expected 'html', 'md', or 'shopify_json'")

    slug = _safe_slug(rec.get("slug") or rec.get("title") or "asset")

    if f == "html":
        html_out = _clean_text(rec.get("html") or "")
        return html_out.encode("utf-8"), "text/html", f"{slug}.html"

    if f == "md":
        fm = "\n".join([
            "---",
            f'title: "{_clean_text(rec.get("title", "")).replace(chr(34), chr(39))}"',
            f'meta_title: "{_clean_text(rec.get("meta_title", "")).replace(chr(34), chr(39))}"',
            f'meta_description: "{_clean_text(rec.get("meta_description", "")).replace(chr(34), chr(39))}"',
            f'target_keyword: "{_clean_text(rec.get("target_keyword", "")).replace(chr(34), chr(39))}"',
            f'content_type: "{rec.get("content_type", "blog_post")}"',
            "---",
            "",
            _clean_text(rec.get("markdown") or ""),
            "",
            "```json",
            _clean_text(json.dumps(rec.get("json_ld") or {}, ensure_ascii=False, indent=2)),
            "```",
            "",
        ])
        return _clean_text(fm).encode("utf-8"), "text/markdown", f"{slug}.md"

    # shopify_json
    body_html = _md_to_html_body(rec.get("markdown") or "") if rec.get("content_type") != "free_tool" else str(rec.get("html") or "")
    shopify_payload = _clean_obj({
        "article": {
            "title": rec.get("title"),
            "handle": slug,
            "body_html": body_html,
            "summary_html": f"<p>{_html.escape(_clean_text(rec.get('answer_first_summary') or ''))}</p>",
            "tags": ", ".join(filter(None, [rec.get("content_type"), rec.get("target_keyword"), rec.get("product")])),
            "published": False,
            "metafields": [
                {"namespace": "global", "key": "title_tag", "value": rec.get("meta_title"), "type": "single_line_text_field"},
                {"namespace": "global", "key": "description_tag", "value": rec.get("meta_description"), "type": "single_line_text_field"},
                {"namespace": "seo_desk", "key": "json_ld", "value": json.dumps(rec.get("json_ld") or {}, ensure_ascii=False), "type": "json"},
            ],
        }
    })
    return json.dumps(shopify_payload, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", f"{slug}-shopify.json"
