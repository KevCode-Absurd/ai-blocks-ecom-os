"""Google Ads Media Buying Desk engine (PRD-06, T7.3).

Manages brand-scoped Google Ads connectivity, CSV ingestion, read-only GAQL sync,
GA4 search bridge telemetry, 4-tier search-term/keyword taxonomy & negatives,
Merchant Center 70-char title optimization, RSA headline auditing, margin-backed
tROAS guardrails, and the 5-Gate Retail Scaling Readiness Checklist.

Storage layout under `<root>/`:
  Raw inputs:
    inputs/google_ads/{campaigns,search_terms,keywords,ads_assets,feed}.csv
    inputs/channel_spend_google_ads.csv   (mirrored on campaigns CSV import / API sync)
  Desk outputs:
    outputs/google_ads_desk/state.json
    outputs/google_ads_desk/keyword_blueprint.json
    outputs/google_ads_desk/negative_keywords.json
    outputs/google_ads_desk/creative_handoff.json
    outputs/google_ads_desk/headline_audit.json
    outputs/google_ads_desk/title_optimizations.json

Hard rules:
  - Brand Wall: zero hardcoded real client brand names, slugs, domains, or SKUs.
  - Zero Em Dashes: all generated blueprints, negative explanations, audit tips,
    and product titles strip \\u2014 via `brand_brain.strip_em_dashes`.
  - Strict Zero-Confounding Truth Gate: unconnected brands return `None` for all
    Google Ads KPIs and `[]` for campaigns. Never copy Meta or Store numbers into
    Google Ads KPIs; Store metrics stay strictly inside `store_context`.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
import shutil
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import yaml

from core import env_util
from core.connect import ad_channels
from core.engine import blended, brand_brain, coherence

CSV_KINDS: tuple[str, ...] = ("campaigns", "search_terms", "keywords", "ads_assets", "feed")
REVENUE_MODES: tuple[str, ...] = ("platform", "overall")
VERTICALS: tuple[str, ...] = ("general", "jewelry_accessories", "fashion_apparel", "electronics", "seasonal")
NEGATIVE_MATCH_TYPES: tuple[str, ...] = ("exact", "phrase", "broad")

GOOGLE_ENV_SLOTS: tuple[str, ...] = ad_channels.GOOGLE_ENV + ad_channels.GOOGLE_ENV_OPTIONAL

_WASTE_TERMS: tuple[str, ...] = (
    "free",
    "diy",
    "job",
    "jobs",
    "salary",
    "career",
    "careers",
    "wholesale",
    "cheap",
    "repair",
    "meaning",
    "pdf",
    "login",
    "used",
    "second hand",
    "secondhand",
    "tutorial",
    "course",
    "torrent",
    "template",
    "vacancy",
    "internship",
    "hiring",
)

_COMPARISON_RE = re.compile(
    r"\b(?:vs\.?|versus|reviews?|alternatives?|best|compar(?:e|ison)|top\s+\d*|worth\s+it)\b",
    re.I,
)
_PROBLEM_RE = re.compile(
    r"\b(?:how|why|gift|gifts|gifting|present|idea|ideas|tips|problem|safe|does\s+it|help|style|outfit|for)\b",
    re.I,
)
_TRANSACTIONAL_RE = re.compile(
    r"\b(?:buy|shop|order|price|cost|online|near\s+me|store|discount|collection|sale|deal)\b",
    re.I,
)
_OBJECTION_RE = re.compile(
    r"\b(?:vs\.?|versus|reviews?|problem|does\s+it|safe|worth\s+it|fake|real|original|return|tarnish|care|warranty|alternatives?)\b",
    re.I,
)

_GENERIC_WEAK_RE = re.compile(
    r"^(?:best\s+quality|shop\s+now|buy\s+now|order\s+now|great\s+products?|high\s+quality|click\s+here|learn\s+more|top\s+quality|best\s+price)$",
    re.I,
)

_BRAND_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "shop", "store", "official", "india", "online",
    "brand", "co", "inc", "llc", "ltd", "pvt", "home", "studio", "house", "com", "www",
})

_RETAIL_STACK_META: tuple[dict[str, str], ...] = (
    {"id": "standard_shopping", "label": "Standard Shopping", "role": "Precision SKU bid & margin-tier control"},
    {"id": "pmax", "label": "Performance Max", "role": "Multi-surface discovery with strict brand exclusions"},
    {"id": "demand_gen", "label": "Demand Gen", "role": "Feed-powered YouTube, Discover & Shorts mid-funnel"},
    {"id": "search_brand", "label": "Brand Search", "role": "High-intent brand defense kept isolated from PMax"},
    {"id": "search_nonbrand", "label": "Non-Brand Search", "role": "4-tier incremental search acquisition"},
)

_CAMPAIGN_COLUMNS = [
    "date", "campaign_id", "campaign", "campaign_type", "spend", "impressions",
    "clicks", "conversions", "conversion_value",
]
_SEARCH_TERM_COLUMNS = [
    "search_term", "match_type", "campaign", "ad_group", "impressions", "clicks",
    "ctr", "spend", "conversions", "conversion_value",
]
_KEYWORD_COLUMNS = [
    "keyword", "match_type", "campaign", "ad_group", "status", "quality_score",
    "max_cpc", "impressions", "clicks", "spend", "conversions", "conversion_value",
]
_ADS_ASSET_COLUMNS = [
    "campaign", "ad_group", "ad_type", "headlines", "descriptions", "final_url",
    "ad_strength", "impressions", "clicks", "spend", "conversions", "conversion_value",
]
_FEED_COLUMNS = [
    "id", "title", "price", "availability", "condition", "gtin", "brand",
    "product_type", "status",
]


# ------------------------------------------------------------------ Text & atomic I/O helpers

def _clean_text(val: Any) -> str:
    return brand_brain.strip_em_dashes(str(val or "")).strip()


def _clean_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return brand_brain.strip_em_dashes(obj)
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return tuple(_clean_obj(x) for x in obj)
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _inputs_dir(root: Path) -> Path:
    return Path(root) / "inputs" / "google_ads"


def _desk_dir(root: Path, create: bool = False) -> Path:
    p = Path(root) / "outputs" / "google_ads_desk"
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


def _persist_desk_state(root: Path) -> None:
    """Persist lightweight desk summary state.json on explicit write operations only."""
    try:
        st = get_connection_status(root)
        _write_json_atomic(
            _desk_dir(root, create=True) / "state.json",
            {"updated_at": _now_iso(), **{k: v for k, v in st.items() if k != "ga4_summary"}},
        )
    except Exception:
        pass


def _read_json(path: Path, default: Any) -> Any:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return default


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = _clean_obj(data)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _read_csv_dicts(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    try:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            return [{str(k): str(v or "") for k, v in row.items() if k is not None} for row in csv.DictReader(fh)]
    except (OSError, csv.Error):
        return []


def _write_csv_atomic(path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({c: row.get(c, "") for c in columns})
    tmp.replace(path)


def _parse_num(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    s = str(val).strip()
    if not s:
        return default
    low = s.lower()
    if low in ("--", "-", "n/a", "na", "null", "none", "nan"):
        return default
    if re.match(r"^<\s*\d+(?:\.\d+)?$", low):
        return default
    cleaned = re.sub(r"[,₹$€£%\s]", "", s)
    cleaned = re.sub(r"^(?:rs\.?|inr|usd|eur|gbp)", "", cleaned, flags=re.I)
    if not cleaned or cleaned in ("--", "-"):
        return default
    try:
        v = float(cleaned)
        return default if pd.isna(v) else v
    except ValueError:
        return default


def _parse_opt_int(val: Any) -> int | None:
    s = str(val or "").strip()
    if not s or s.lower() in ("--", "-", "n/a", "na", "null", "none"):
        return None
    n = _parse_num(s, default=-1.0)
    return int(round(n)) if n >= 0 else None


def _round_opt(val: float | None, nd: int = 2) -> float | None:
    if val is None or pd.isna(val):
        return None
    r = round(float(val), nd)
    return 0.0 if r == 0 else r


def _div(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    fb = float(b)
    if fb == 0.0:
        return None
    return float(a) / fb


def _norm_col(col: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(col or "").strip().lower()).strip("_")


def _ro(db_path: Path):
    """Read-only warehouse connection; inside a console GET it reuses the GET's open database (core/memory/read_scope.py)."""
    from core.memory.read_scope import ro
    return ro(db_path)


def _has_table(con: duckdb.DuckDBPyConnection, schema: str, table: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = ? AND table_name = ?",
        [schema, table],
    ).fetchone()
    return bool(row)


# ------------------------------------------------------------------ Brand Brain context extraction

def _load_brand_context(root: Path) -> dict[str, Any]:
    """Compile canonical Brand Brain + legacy numbered markdown + brand_brain.json / catalog.json."""
    root = Path(root)
    ctx = brand_brain.compile_context(root, "general", max_chars=6000)

    bb_json: dict[str, Any] = {}
    bb_path = root / "brand_brain.json"
    if bb_path.is_file():
        try:
            loaded = json.loads(bb_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                bb_json = loaded
        except (OSError, ValueError):
            pass

    ident = bb_json.get("identity") if isinstance(bb_json.get("identity"), dict) else {}
    brand_name = _clean_text(ctx.get("brand_name") or ident.get("name") or root.name)
    store_url = _clean_text(ctx.get("store_url") or ident.get("store_domain") or "")
    category = _clean_text(ident.get("category") or "")

    # Read optional legacy numbered files if present (01_identity.md, 03_products_offer.md, 04_avatars.md, 05_competitors.md)
    legacy_texts: dict[str, str] = {}
    bb_dir = root / "brand_brain"
    for fname in ("01_identity.md", "02_products.md", "03_products_offer.md", "03_customers.md", "04_avatars.md", "05_competitors.md", "08_competitors.md"):
        fp = bb_dir / fname
        if fp.is_file():
            try:
                legacy_texts[fname] = _clean_text(fp.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass

    if not category and legacy_texts.get("01_identity.md"):
        m_cat = re.search(r"(?im)^[-*]?\s*\**\s*category\s*\**\s*[:|-]\s*(.+)$", legacy_texts["01_identity.md"])
        if m_cat:
            category = _clean_text(m_cat.group(1))

    # Build unified product catalog list
    catalog: list[dict[str, str]] = []
    seen_prod: set[str] = set()

    def _add_product(name: str, price: str = "", what: str = "", features: str = "", benefit: str = "", url: str = "") -> None:
        clean_n = _clean_text(name)
        if not clean_n or clean_n.lower() in seen_prod:
            return
        seen_prod.add(clean_n.lower())
        catalog.append({
            "name": clean_n,
            "price": _clean_text(price),
            "what_it_is": _clean_text(what),
            "key_features": _clean_text(features),
            "core_benefit": _clean_text(benefit),
            "url": _clean_text(url),
        })

    for p in (ctx.get("products") or {}).get("catalog") or []:
        if isinstance(p, dict) and p.get("name"):
            _add_product(
                p.get("name", ""),
                p.get("price", ""),
                p.get("what_it_is", ""),
                p.get("key_features", ""),
                p.get("core_benefit", ""),
                p.get("url", ""),
            )

    # Fallback / augment from legacy 03_products_offer.md / 02_products.md
    for legacy_key in ("03_products_offer.md", "02_products.md"):
        ltxt = legacy_texts.get(legacy_key, "")
        if not ltxt:
            continue
        for m in re.finditer(r"(?m)^###\s+(?:\d+\.\s*)?(.+)$", ltxt):
            _add_product(m.group(1).strip())
        for m in re.finditer(r"(?m)^\|\s*([^|\n]{3,80}?)\s*\|\s*(?:₹|Rs\.?|\$|€|£)?[\d,]+", ltxt):
            cand = m.group(1).strip()
            if cand.lower() not in ("product", "item", "name", "sku", "---") and not cand.startswith("-"):
                _add_product(cand)

    # Augment from brand_brain.json catalog & optional catalog.json
    bb_cat = bb_json.get("catalog") if isinstance(bb_json.get("catalog"), dict) else {}
    for sku in (bb_cat.get("hero_skus") or []) + (bb_cat.get("gateway_skus") or []) + (bb_cat.get("items") or []):
        if isinstance(sku, dict):
            _add_product(
                str(sku.get("name") or sku.get("title") or sku.get("sku") or ""),
                str(sku.get("price") or ""),
                str(sku.get("description") or sku.get("what_it_is") or ""),
                str(sku.get("features") or sku.get("key_features") or ""),
                str(sku.get("benefit") or sku.get("core_benefit") or ""),
                str(sku.get("url") or ""),
            )
        elif isinstance(sku, str):
            _add_product(sku)

    cat_json_path = root / "catalog.json"
    if cat_json_path.is_file():
        try:
            cj = json.loads(cat_json_path.read_text(encoding="utf-8"))
            items = cj if isinstance(cj, list) else (cj.get("products") or cj.get("items") or [] if isinstance(cj, dict) else [])
            for it in items:
                if isinstance(it, dict):
                    _add_product(
                        str(it.get("title") or it.get("name") or it.get("sku") or ""),
                        str(it.get("price") or ""),
                        str(it.get("description") or ""),
                        str(it.get("features") or it.get("material") or ""),
                        str(it.get("benefit") or ""),
                        str(it.get("url") or ""),
                    )
        except (OSError, ValueError):
            pass

    # Extract competitors from canonical + legacy 05_competitors.md / 08_competitors.md
    competitors: list[str] = []
    seen_comp: set[str] = set()

    def _add_comp(name: str) -> None:
        c = _clean_text(name).strip("*_`")
        if not c or len(c) < 2 or c.lower() in ("competitor", "brand", "brand / listing", "market alternatives", "---"):
            return
        if c.startswith("-") or "{" in c:
            return
        if c.lower() not in seen_comp:
            seen_comp.add(c.lower())
            competitors.append(c)

    for row in (ctx.get("competitors") or {}).get("landscape") or []:
        if isinstance(row, dict):
            nm = row.get("Competitor") or row.get("Brand / listing") or row.get("Brand") or ""
            _add_comp(nm)
    for comp_file in ("05_competitors.md", "08_competitors.md"):
        ctxt = legacy_texts.get(comp_file, "")
        if not ctxt:
            continue
        for m in re.finditer(r"(?m)^\|\s*([^|\n]{2,60}?)\s*\|", ctxt):
            cell = m.group(1).strip()
            if not set(cell) <= set("-: "):
                _add_comp(cell)
        for m in re.finditer(r"(?m)^(?:[-*]|\d+\.)\s+\*\*([^*:\n]{2,50})\*\*", ctxt):
            _add_comp(m.group(1))
        for m in re.finditer(r"(?m)^###\s+(.+)$", ctxt):
            _add_comp(m.group(1))

    # Extract pain points & objections from canonical avatars + legacy 04_avatars.md / 03_customers.md
    pains: list[str] = []
    objections: list[str] = []
    avatar_names: list[str] = []
    for av in ctx.get("avatars") or []:
        if av.get("name"):
            avatar_names.append(_clean_text(av["name"]))
        for p in av.get("pain_points") or []:
            cp = _clean_text(p)
            if cp and cp not in pains:
                pains.append(cp)
        for obj in av.get("objections") or []:
            if isinstance(obj, dict) and obj.get("objection"):
                co = _clean_text(obj["objection"])
                if co and co not in objections:
                    objections.append(co)

    for av_file in ("04_avatars.md", "03_customers.md"):
        atxt = legacy_texts.get(av_file, "")
        if not atxt:
            continue
        for m in re.finditer(r"(?im)^[-*]\s+\*\*(?:pain|fears?|worries?|problem)\*\*\s*:\s*(.+)$", atxt):
            val = _clean_text(m.group(1))
            if val and val not in pains:
                pains.append(val)
        for m in re.finditer(r'(?m)^[-*]\s+"([^"]{6,120})"', atxt):
            val = _clean_text(m.group(1))
            if "?" in val and val not in objections:
                objections.append(val)

    # Brand tokens for brand defense / classification
    brand_tokens: list[str] = []
    raw_name_tokens = re.findall(r"[a-z0-9]{2,}", brand_name.lower())
    for tok in raw_name_tokens:
        if tok not in _BRAND_STOPWORDS and tok not in brand_tokens:
            brand_tokens.append(tok)
    if store_url:
        host = re.sub(r"^https?://", "", store_url.lower()).split("/")[0]
        dom_stem = host.split(".")[0] if "." in host else host
        if dom_stem and len(dom_stem) >= 3 and dom_stem not in _BRAND_STOPWORDS and dom_stem not in brand_tokens:
            brand_tokens.append(dom_stem)

    # Economics
    econ = bb_json.get("economics") if isinstance(bb_json.get("economics"), dict) else {}
    guardrails = list(ctx.get("guardrails") or [])
    usps = list(ctx.get("usps") or [])

    return {
        "brand_name": brand_name,
        "store_url": store_url,
        "category": category or "D2C ecommerce",
        "hero_product": _clean_text(ctx.get("hero_product") or (catalog[0]["name"] if catalog else brand_name)),
        "catalog": catalog,
        "competitors": competitors,
        "pains": pains,
        "objections": objections,
        "avatar_names": avatar_names,
        "usps": usps,
        "guardrails": guardrails,
        "brand_tokens": brand_tokens,
        "economics": econ,
    }


def _classify_campaign_type(campaign_name: str, raw_type: str = "", brand_tokens: list[str] | None = None) -> str:
    rt = str(raw_type or "").strip().lower().replace("-", "_").replace(" ", "_")
    cn = str(campaign_name or "").strip().lower()
    if rt in ("pmax", "standard_shopping", "demand_gen", "search_brand", "search_nonbrand"):
        return rt
    if "demand" in rt or "discover" in rt or "youtube" in rt or "video" in rt or any(k in cn for k in ("demand gen", "demand_gen", "demandgen", "discovery", "youtube")):
        return "demand_gen"
    if "performance_max" in rt or "pmax" in rt or re.search(r"\bp[\s_-]?max\b|performance\s+max", cn):
        return "pmax"
    if "shopping" in rt or "shopping" in cn or "std shop" in cn:
        return "standard_shopping"
    # Search / generic: distinguish brand vs non-brand (check non-brand first!)
    if re.search(r"\bnon[\s_-]?brand\b", cn):
        return "search_nonbrand"
    if re.search(r"\bbrand(?:ed)?\b", cn):
        return "search_brand"
    if brand_tokens and any(re.search(rf"\b{re.escape(tok)}\b", cn) for tok in brand_tokens if len(tok) >= 3):
        return "search_brand"
    return "search_nonbrand"


# ------------------------------------------------------------------ GA4 Telemetry Reader (Read-only)

def _read_ga4_telemetry(root: Path, frm_used: str | None = None, to_used: str | None = None) -> dict[str, Any]:
    """Read real GA4 tables from warehouse.duckdb (read-only) with inputs/ga4/*.csv fallback."""
    root = Path(root)
    db_path = root / "warehouse.duckdb"
    empty = {
        "connected": False,
        "date_min": None,
        "date_max": None,
        "site_baseline": {
            "sessions": None, "engaged_sessions": None, "engagement_rate": None,
            "add_to_cart": None, "begin_checkout": None, "purchases": None,
            "revenue": None, "cvr": None,
        },
        "google_search": {
            "sessions": None, "engaged_sessions": None, "engagement_rate": None,
            "add_to_carts": None, "checkouts": None, "purchases": None,
            "revenue": None, "cvr": None,
        },
        "google_cpc": {
            "sessions": None, "engaged_sessions": None, "purchases": None,
            "revenue": None, "cvr": None,
        },
        "google_organic": {
            "sessions": None, "engaged_sessions": None, "purchases": None,
            "revenue": None, "cvr": None,
        },
        "top_landing_pages": [],
        "daily_search_sessions": {},
    }

    traffic_rows: list[dict[str, Any]] = []
    landing_rows: list[dict[str, Any]] = []
    funnel_rows: list[dict[str, Any]] = []

    if db_path.is_file():
        con = None
        try:
            con = _ro(db_path)
            if _has_table(con, "ga4", "traffic_daily"):
                df_t = con.execute("SELECT * FROM ga4.traffic_daily").df()
                if not df_t.empty:
                    df_t.columns = [c.lower() for c in df_t.columns]
                    traffic_rows = df_t.to_dict("records")
            if _has_table(con, "ga4", "landing_pages"):
                df_l = con.execute("SELECT * FROM ga4.landing_pages").df()
                if not df_l.empty:
                    df_l.columns = [c.lower() for c in df_l.columns]
                    landing_rows = df_l.to_dict("records")
            if _has_table(con, "ga4", "funnel_daily"):
                df_f = con.execute("SELECT * FROM ga4.funnel_daily").df()
                if not df_f.empty:
                    df_f.columns = [c.lower() for c in df_f.columns]
                    funnel_rows = df_f.to_dict("records")
        except Exception:
            pass
        finally:
            if con is not None:
                con.close()

    # Fallback to inputs/ga4/*.csv if DuckDB doesn't have ga4.* loaded yet
    ga_dir = root / "inputs" / "ga4"
    if not traffic_rows and (ga_dir / "traffic_daily.csv").is_file():
        traffic_rows = _read_csv_dicts(ga_dir / "traffic_daily.csv")
    if not landing_rows and (ga_dir / "landing_pages.csv").is_file():
        landing_rows = _read_csv_dicts(ga_dir / "landing_pages.csv")
    if not funnel_rows and (ga_dir / "funnel_daily.csv").is_file():
        funnel_rows = _read_csv_dicts(ga_dir / "funnel_daily.csv")

    if not traffic_rows and not landing_rows and not funnel_rows:
        return empty

    all_dates = [
        str(r.get("date") or "")[:10]
        for r in (traffic_rows + funnel_rows)
        if str(r.get("date") or "")[:10]
    ]
    date_min = min(all_dates) if all_dates else None
    date_max = max(all_dates) if all_dates else None

    def _in_win(r: dict[str, Any]) -> bool:
        d = str(r.get("date") or "")[:10]
        if not d or not frm_used or not to_used:
            return True
        return frm_used <= d <= to_used

    t_win = [r for r in traffic_rows if _in_win(r)]
    f_win = [r for r in funnel_rows if _in_win(r)]

    def _is_google_search(r: dict[str, Any]) -> bool:
        ch = str(r.get("channel") or "").strip().lower()
        src = str(r.get("source") or "").strip().lower()
        sm = str(r.get("source_medium") or "").strip().lower()
        if ch in ("search", "paid_search", "organic_search", "google", "google_ads"):
            return True
        if src in ("google", "bing", "yahoo", "duckduckgo", "ecosia"):
            return True
        if sm.startswith("google") or " / cpc" in sm or " / ppc" in sm:
            return True
        return False

    def _is_google_cpc(r: dict[str, Any]) -> bool:
        ch = str(r.get("channel") or "").strip().lower()
        med = str(r.get("medium") or "").strip().lower()
        sm = str(r.get("source_medium") or "").strip().lower()
        src = str(r.get("source") or "").strip().lower()
        if ch in ("paid_search", "google_ads"):
            return True
        is_g = src == "google" or sm.startswith("google") or ch == "search"
        is_paid_m = med in ("cpc", "ppc", "paid", "pmax", "paid_search") or any(x in sm for x in ("/ cpc", "/ ppc", "/ paid"))
        return is_g and is_paid_m

    def _is_google_organic(r: dict[str, Any]) -> bool:
        ch = str(r.get("channel") or "").strip().lower()
        med = str(r.get("medium") or "").strip().lower()
        sm = str(r.get("source_medium") or "").strip().lower()
        src = str(r.get("source") or "").strip().lower()
        if ch == "organic_search":
            return True
        is_g = src == "google" or sm.startswith("google") or ch == "search"
        return is_g and (med == "organic" or "/ organic" in sm)

    # Sitewide totals
    if t_win:
        site_sess = sum(_parse_num(r.get("sessions")) for r in t_win)
        site_eng = sum(_parse_num(r.get("engaged_sessions")) for r in t_win)
        site_atc = sum(_parse_num(r.get("add_to_carts") or r.get("add_to_cart")) for r in t_win)
        site_chk = sum(_parse_num(r.get("checkouts") or r.get("begin_checkout")) for r in t_win)
        site_pur = sum(_parse_num(r.get("purchases")) for r in t_win)
        site_rev = sum(_parse_num(r.get("revenue")) for r in t_win)
    elif f_win:
        site_sess = sum(_parse_num(r.get("sessions")) for r in f_win)
        site_eng = sum(_parse_num(r.get("engaged_sessions")) for r in f_win)
        site_atc = sum(_parse_num(r.get("add_to_cart")) for r in f_win)
        site_chk = sum(_parse_num(r.get("begin_checkout")) for r in f_win)
        site_pur = sum(_parse_num(r.get("ecommerce_purchases") or r.get("purchase")) for r in f_win)
        site_rev = sum(_parse_num(r.get("revenue")) for r in f_win)
    else:
        site_sess = site_eng = site_atc = site_chk = site_pur = site_rev = 0.0

    # If funnel_daily has richer ATC/checkout counts than traffic_daily, fill them
    if f_win and site_atc == 0:
        site_atc = sum(_parse_num(r.get("add_to_cart")) for r in f_win)
    if f_win and site_chk == 0:
        site_chk = sum(_parse_num(r.get("begin_checkout")) for r in f_win)

    search_rows = [r for r in t_win if _is_google_search(r)]
    cpc_rows = [r for r in t_win if _is_google_cpc(r)]
    org_rows = [r for r in t_win if _is_google_organic(r)]

    daily_search: dict[str, int] = defaultdict(int)
    for r in search_rows:
        dt = str(r.get("date") or "")[:10]
        if dt:
            daily_search[dt] += int(round(_parse_num(r.get("sessions"))))

    def _agg_subset(rows_list: list[dict[str, Any]], include_funnel: bool = False) -> dict[str, Any]:
        sess = sum(_parse_num(r.get("sessions")) for r in rows_list)
        eng = sum(_parse_num(r.get("engaged_sessions")) for r in rows_list)
        pur = sum(_parse_num(r.get("purchases")) for r in rows_list)
        rev = sum(_parse_num(r.get("revenue")) for r in rows_list)
        out = {
            "sessions": int(round(sess)),
            "engaged_sessions": int(round(eng)),
            "engagement_rate": _round_opt(_div(eng * 100.0, sess), 2),
            "purchases": int(round(pur)),
            "revenue": _round_opt(rev, 2),
            "cvr": _round_opt(_div(pur * 100.0, sess), 2),
        }
        if include_funnel:
            out["add_to_carts"] = int(round(sum(_parse_num(r.get("add_to_carts")) for r in rows_list)))
            out["checkouts"] = int(round(sum(_parse_num(r.get("checkouts")) for r in rows_list)))
        return out

    # Top landing pages (Google/search filtered prioritized, plus sitewide fallback)
    search_lps = [r for r in landing_rows if _is_google_search(r)]
    lp_source = search_lps if search_lps else landing_rows
    lp_agg: dict[tuple[str, str], dict[str, Any]] = {}
    for r in lp_source:
        path = str(r.get("landing_page") or "/").strip()
        sm = str(r.get("source_medium") or r.get("channel") or "").strip()
        key = (path, sm)
        cur = lp_agg.setdefault(key, {
            "landing_page": path,
            "source_medium": sm,
            "channel": str(r.get("channel") or ("search" if _is_google_search(r) else "other")),
            "sessions": 0.0,
            "engaged_sessions": 0.0,
            "purchases": 0.0,
            "revenue": 0.0,
        })
        cur["sessions"] += _parse_num(r.get("sessions"))
        cur["engaged_sessions"] += _parse_num(r.get("engaged_sessions"))
        cur["purchases"] += _parse_num(r.get("purchases"))
        cur["revenue"] += _parse_num(r.get("revenue"))

    top_lps = []
    for cur in sorted(lp_agg.values(), key=lambda x: (-x["sessions"], -x["revenue"]))[:12]:
        s_v = cur["sessions"]
        e_v = cur["engaged_sessions"]
        p_v = cur["purchases"]
        top_lps.append({
            "landing_page": cur["landing_page"],
            "source_medium": cur["source_medium"],
            "channel": cur["channel"],
            "sessions": int(round(s_v)),
            "engaged_sessions": int(round(e_v)),
            "engagement_rate": _round_opt(_div(e_v * 100.0, s_v), 2),
            "purchases": int(round(p_v)),
            "revenue": _round_opt(cur["revenue"], 2),
            "cvr": _round_opt(_div(p_v * 100.0, s_v), 2),
        })

    return {
        "connected": True,
        "date_min": date_min,
        "date_max": date_max,
        "site_baseline": {
            "sessions": int(round(site_sess)),
            "engaged_sessions": int(round(site_eng)),
            "engagement_rate": _round_opt(_div(site_eng * 100.0, site_sess), 2),
            "add_to_cart": int(round(site_atc)),
            "begin_checkout": int(round(site_chk)),
            "purchases": int(round(site_pur)),
            "revenue": _round_opt(site_rev, 2),
            "cvr": _round_opt(_div(site_pur * 100.0, site_sess), 2),
        },
        "google_search": _agg_subset(search_rows, include_funnel=True),
        "google_cpc": _agg_subset(cpc_rows, include_funnel=False),
        "google_organic": _agg_subset(org_rows, include_funnel=False),
        "top_landing_pages": top_lps,
        "daily_search_sessions": dict(daily_search),
    }


# ------------------------------------------------------------------ 1. Connection Status & Config

def _brand_env_flags(root: Path) -> dict[str, bool]:
    """Read boolean presence of Google Ads slots from the brand's own .env only."""
    root = Path(root)
    brand_env = env_util.load_env(root, allow_workspace_fallback=False)
    flags = {k: bool((brand_env.get(k) or "").strip()) for k in GOOGLE_ENV_SLOTS}
    # Also respect core.console.sources._env_names only for brand .env keys (never cross-brand)
    try:
        from core.console import sources as src_mod
        if (root / ".env").is_file():
            names = src_mod._env_names(root)
            # Only intersect with keys actually present in root/.env to preserve Brand Wall
            local_only = set(env_util.parse_env_file(root / ".env").keys())
            for k in GOOGLE_ENV_SLOTS:
                if k in (names & local_only):
                    flags[k] = True
    except Exception:
        pass
    return flags


def get_connection_status(root: Path) -> dict[str, Any]:
    """Read-only Google Ads + GA4 connection status (never exposes secret values)."""
    root = Path(root)
    g_cfg: dict[str, Any] = {}
    config_error: str | None = None
    try:
        blk = ad_channels.config(root)
        raw_g = blk.get("google_ads") if isinstance(blk, dict) else None
        if isinstance(raw_g, dict):
            g_cfg = dict(raw_g)
    except Exception as exc:
        config_error = str(exc)

    env_flags = _brand_env_flags(root)
    env_slots = [
        {"name": k, "set": bool(env_flags.get(k, False)), "required": k in ad_channels.GOOGLE_ENV}
        for k in GOOGLE_ENV_SLOTS
    ]
    has_api_keys = all(bool(env_flags.get(k, False)) for k in ad_channels.GOOGLE_ENV)
    customer_id = str(g_cfg.get("customer_id") or "").strip()
    api_configured = bool(has_api_keys and re.sub(r"\D", "", customer_id))

    # Inspect inputs/google_ads/*.csv
    gdir = _inputs_dir(root)
    files_info: dict[str, dict[str, Any]] = {}
    for kind in CSV_KINDS:
        fp = gdir / f"{kind}.csv"
        rows_n = len(_read_csv_dicts(fp)) if fp.is_file() else 0
        files_info[kind] = {
            "exists": fp.is_file() and rows_n > 0,
            "rows": rows_n,
            "path": f"inputs/google_ads/{kind}.csv",
            "updated_at": datetime.fromtimestamp(fp.stat().st_mtime).isoformat(timespec="seconds") if fp.is_file() else None,
        }

    has_campaigns = files_info["campaigns"]["exists"]
    has_search_terms = files_info["search_terms"]["exists"]
    has_keywords = files_info["keywords"]["exists"]
    has_ads_assets = files_info["ads_assets"]["exists"]
    has_feed = files_info["feed"]["exists"]
    has_any_google_csv = any(v["exists"] for v in files_info.values())

    # Inspect channel_spend_google_ads.csv & channel_spend.csv
    cs_google_path = root / ad_channels.GOOGLE_FILE
    has_cs_file = cs_google_path.is_file() and len(_read_csv_dicts(cs_google_path)) > 0
    has_csv_spend_rows = False
    try:
        sp = ad_channels.spend_rows(root)
        if sp is not None and not sp.empty:
            has_csv_spend_rows = bool(sp["channel"].astype(str).str.lower().eq("google_ads").any())
    except Exception:
        has_csv_spend_rows = False

    # Inspect main.channel_spend in DuckDB (read-only)
    db_google_rows = 0
    db_path = root / "warehouse.duckdb"
    if db_path.is_file():
        con = None
        try:
            con = _ro(db_path)
            if _has_table(con, "main", "channel_spend"):
                row = con.execute(
                    "SELECT count(*) FROM main.channel_spend WHERE lower(coalesce(channel, '')) = 'google_ads'"
                ).fetchone()
                db_google_rows = int(row[0] or 0) if row else 0
        except Exception:
            db_google_rows = 0
        finally:
            if con is not None:
                con.close()

    has_channel_spend = bool(db_google_rows > 0 or has_cs_file or has_csv_spend_rows)
    has_google_ads = bool(api_configured or has_channel_spend or has_any_google_csv)

    ga4_summary = _read_ga4_telemetry(root)
    has_ga4 = bool(ga4_summary.get("connected"))

    if has_google_ads:
        status = "connected"
    elif has_ga4:
        status = "ga4_only"
    else:
        status = "not_connected"

    if g_cfg:
        route = str(g_cfg.get("route") or "api")
    elif has_any_google_csv or has_channel_spend:
        route = "csv"
    else:
        route = "not_set"

    return _clean_obj({
        "status": status,
        "has_google_ads": has_google_ads,
        "has_api_keys": has_api_keys,
        "api_configured": api_configured,
        "has_ga4": has_ga4,
        "has_campaigns": has_campaigns,
        "has_channel_spend": has_channel_spend,
        "has_search_terms": has_search_terms,
        "has_keywords": has_keywords,
        "has_ads_assets": has_ads_assets,
        "has_feed": has_feed,
        "db_google_rows": db_google_rows,
        "customer_id": customer_id,
        "route": route,
        "history_days": int(g_cfg.get("history_days", 365)) if g_cfg else 365,
        "lookback_days": int(g_cfg.get("lookback_days", 30)) if g_cfg else 30,
        "env_slots": env_slots,
        "files": files_info,
        "ga4_summary": ga4_summary,
        "config_error": config_error,
    })


def _save_google_env_secrets(root: Path, secrets_map: dict[str, Any]) -> list[str]:
    """Write allowed GOOGLE_ADS_* secrets to root/.env safely with .env.bak backup."""
    updates: dict[str, str] = {}
    for k, v in secrets_map.items():
        key = str(k or "").strip()
        if key not in GOOGLE_ENV_SLOTS:
            raise ValueError(f"Unsupported Google Ads .env key {key!r}")
        val = str(v or "").strip()
        if not val:
            continue
        if any(ch in val for ch in ("\r", "\n", "\x00")):
            raise ValueError(f"{key}: value must be a single line")
        if len(val) > 4000:
            raise ValueError(f"{key}: value is too long")
        updates[key] = val
    if not updates:
        return []
    env_p = Path(root) / ".env"
    if env_p.exists():
        shutil.copy2(env_p, env_p.with_name(".env.bak"))
        lines = env_p.read_text(encoding="utf-8", errors="ignore").splitlines()
    else:
        from core.pack import setup
        lines = setup.ENV_SLOTS.splitlines()
    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        m = re.match(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=", line)
        if m and m.group(1) in updates:
            k = m.group(1)
            new_lines.append(f"{k}={updates[k]}")
            seen.add(k)
        else:
            new_lines.append(line)
    for k, v in updates.items():
        if k not in seen:
            new_lines.append(f"{k}={v}")
    tmp = env_p.with_name(".env.tmp")
    tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    tmp.replace(env_p)
    return sorted(updates)


def save_google_connection(root: Path, body: dict) -> dict[str, Any]:
    """Update connections.yaml under ad_channels.google_ads with .bak backup (never writes secrets to YAML)."""
    from core.console import sources

    root = Path(root)
    body = body if isinstance(body, dict) else {}

    route = str(body.get("route") or "api").strip().lower()
    if route not in ("api", "csv"):
        raise ValueError("route must be 'api' or 'csv'")

    customer_id = str(body.get("customer_id") or "").strip()
    if customer_id:
        digits = re.sub(r"\D", "", customer_id)
        if len(digits) < 6 or len(digits) > 15:
            raise ValueError("customer_id must be a valid Google Ads customer ID (e.g. 123-456-7890)")

    history_days = int(body.get("history_days") if body.get("history_days") not in (None, "") else 365)
    lookback_days = int(body.get("lookback_days") if body.get("lookback_days") not in (None, "") else 30)
    history_days = max(1, min(1095, history_days))
    lookback_days = max(1, min(90, lookback_days))

    cpath = root / "connections.yaml"
    cur = {}
    if cpath.is_file():
        cur = yaml.safe_load(cpath.read_text(encoding="utf-8")) or {}
        if not isinstance(cur, dict):
            raise ValueError("connections.yaml is not a mapping")

    ad_blk = dict(cur.get("ad_channels") or {}) if isinstance(cur.get("ad_channels"), dict) else {}
    g_prev = dict(ad_blk.get("google_ads") or {}) if isinstance(ad_blk.get("google_ads"), dict) else {}

    g_new = {
        **g_prev,
        "route": route,
        "customer_id": customer_id or g_prev.get("customer_id") or "",
        "history_days": history_days,
        "lookback_days": lookback_days,
    }
    ad_blk["google_ads"] = g_new
    bak = sources.write_section(cpath, "ad_channels", ad_blk)

    # Handle optional secrets dict cleanly into .env ONLY (never YAML!)
    saved_keys: list[str] = []
    secrets_in = body.get("secrets")
    if isinstance(secrets_in, dict) and any(str(v or "").strip() for v in secrets_in.values()):
        saved_keys = _save_google_env_secrets(root, secrets_in)

    # Check if caller passed flat secret-looking keys outside `secrets`
    secret_hint_keys = [
        k for k in body
        if k.upper() in GOOGLE_ENV_SLOTS or k.lower() in ("developer_token", "client_id", "client_secret", "refresh_token", "login_customer_id")
    ]
    env_rel = f"clients/{root.name}/.env"
    notice = (
        f"API credentials belong strictly in {env_rel} (never stored in connections.yaml)."
        if secret_hint_keys and not saved_keys
        else (f"Saved {', '.join(saved_keys)} to {env_rel}." if saved_keys else f"Put API secrets in {env_rel} when using API sync.")
    )

    _persist_desk_state(root)

    return _clean_obj({
        "ok": True,
        "saved": True,
        "config": g_new,
        "backup": f"clients/{root.name}/{bak.name}" if bak else None,
        "env_file": env_rel,
        "saved_keys": saved_keys,
        "notice": notice,
        "status": get_connection_status(root),
    })


# ------------------------------------------------------------------ 2. CSV Importer & DuckDB Mirroring

def _sync_channel_spend_duckdb(root: Path) -> dict[str, Any]:
    """Rebuild main.channel_spend in warehouse.duckdb when the warehouse exists."""
    db_path = Path(root) / "warehouse.duckdb"
    if not db_path.is_file():
        return {"rebuilt": False, "reason": "warehouse.duckdb not present"}
    con = duckdb.connect(str(db_path))
    try:
        con.execute("BEGIN")
        res = blended.build_tables(con, root)
        con.execute("COMMIT")
        return {"rebuilt": True, **res}
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


_CSV_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "campaigns": {
        "date": ("date", "day", "segments_date", "reporting_starts", "month"),
        "campaign_id": ("campaign_id", "id"),
        "campaign": ("campaign", "campaign_name"),
        "campaign_type": ("campaign_type", "type", "advertising_channel_type", "channel_type", "campaign_subtype"),
        "spend": ("spend", "cost", "amount_spent", "cost_inr", "cost_usd", "cost_micros"),
        "impressions": ("impressions", "impr", "imprs"),
        "clicks": ("clicks", "link_clicks"),
        "conversions": ("conversions", "conv", "all_conv", "purchases"),
        "conversion_value": ("conversion_value", "conv_value", "all_conv_value", "conversions_value", "total_conv_value", "revenue", "purchase_value", "value"),
    },
    "search_terms": {
        "search_term": ("search_term", "search_query", "query", "term"),
        "match_type": ("match_type", "query_match_type", "match"),
        "campaign": ("campaign", "campaign_name"),
        "ad_group": ("ad_group", "ad_group_name", "adgroup"),
        "impressions": ("impressions", "impr", "imprs"),
        "clicks": ("clicks",),
        "ctr": ("ctr", "click_through_rate"),
        "spend": ("spend", "cost", "amount_spent", "cost_inr", "cost_usd"),
        "conversions": ("conversions", "conv", "all_conv", "purchases"),
        "conversion_value": ("conversion_value", "conv_value", "all_conv_value", "conversions_value", "total_conv_value", "revenue", "value"),
    },
    "keywords": {
        "keyword": ("keyword", "search_keyword", "criterion", "keyword_text", "text"),
        "match_type": ("match_type", "keyword_match_type", "match"),
        "campaign": ("campaign", "campaign_name"),
        "ad_group": ("ad_group", "ad_group_name", "adgroup"),
        "status": ("status", "keyword_status", "state"),
        "quality_score": ("quality_score", "qual_score", "qs"),
        "max_cpc": ("max_cpc", "cpc", "avg_cpc", "average_cpc", "cpc_bid"),
        "impressions": ("impressions", "impr", "imprs"),
        "clicks": ("clicks",),
        "spend": ("spend", "cost", "amount_spent", "cost_inr", "cost_usd"),
        "conversions": ("conversions", "conv", "all_conv", "purchases"),
        "conversion_value": ("conversion_value", "conv_value", "all_conv_value", "conversions_value", "total_conv_value", "revenue", "value"),
    },
    "ads_assets": {
        "campaign": ("campaign", "campaign_name"),
        "ad_group": ("ad_group", "ad_group_name", "adgroup"),
        "ad_type": ("ad_type", "type", "asset_type"),
        "headlines": ("headlines", "headline", "long_headlines"),
        "descriptions": ("descriptions", "description"),
        "final_url": ("final_url", "final_urls", "landing_page", "url"),
        "ad_strength": ("ad_strength", "strength"),
        "impressions": ("impressions", "impr", "imprs"),
        "clicks": ("clicks",),
        "spend": ("spend", "cost", "amount_spent", "cost_inr", "cost_usd"),
        "conversions": ("conversions", "conv", "all_conv", "purchases"),
        "conversion_value": ("conversion_value", "conv_value", "all_conv_value", "conversions_value", "total_conv_value", "revenue", "value"),
    },
    "feed": {
        "id": ("id", "sku", "item_id", "offer_id", "product_id", "retailer_id"),
        "title": ("title", "product_title", "name", "item_title"),
        "price": ("price", "sale_price", "mrp"),
        "availability": ("availability", "stock_status", "in_stock"),
        "condition": ("condition",),
        "gtin": ("gtin", "mpn", "barcode", "ean", "upc"),
        "brand": ("brand", "vendor"),
        "product_type": ("product_type", "google_product_category", "category", "product_category"),
        "status": ("status", "issues", "item_issues", "approval_status", "feed_status"),
    },
}


def _detect_header_and_rows(csv_text: str, kind: str) -> tuple[list[str], list[list[str]], list[str]]:
    """Skip Google Ads UI banner lines (top 1-2 lines) and return (headers, data_rows, banner_lines)."""
    text = str(csv_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = [ln for ln in text.splitlines() if ln.strip()]
    if not raw_lines:
        raise ValueError("CSV text is empty")

    # Detect delimiter from header candidate lines
    sample = "\n".join(raw_lines[:6])
    delimiter = "\t" if ("\t" in sample and sample.count("\t") >= sample.count(",")) else ","

    known_aliases: set[str] = set()
    for als in _CSV_ALIASES[kind].values():
        known_aliases.update(als)
    if kind == "ads_assets":
        for i in range(1, 16):
            known_aliases.add(f"headline_{i}")
        for i in range(1, 5):
            known_aliases.add(f"description_{i}")

    parsed = list(csv.reader(raw_lines, delimiter=delimiter))
    best_idx = 0
    best_score = -1
    for idx in range(min(5, len(parsed))):
        cells = [_norm_col(c) for c in parsed[idx] if str(c).strip()]
        if not cells:
            continue
        matches = sum(1 for c in cells if c in known_aliases)
        score = matches * 10 + len(cells)
        # Penalize obvious 1-cell banner lines like "Search terms report" or date range line
        if len(cells) <= 2 and matches == 0:
            score = -10
        if matches >= 2 and score > best_score:
            best_score = score
            best_idx = idx
        elif best_score < 0 and len(cells) >= 3:
            best_score = score
            best_idx = idx

    banners = [raw_lines[i] for i in range(best_idx)]
    headers = [str(h or "").strip() for h in parsed[best_idx]]
    data_rows = parsed[best_idx + 1:]
    return headers, data_rows, banners


def _extract_date_from_banners(banners: list[str]) -> str:
    """Try extracting an end date from Google Ads UI banner lines if Day column was omitted."""
    joined = " ".join(banners)
    # Match ISO date or 'Oct 10, 2026'
    iso_matches = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", joined)
    if iso_matches:
        return iso_matches[-1]
    for m in re.finditer(r"([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})", joined):
        dt = pd.to_datetime(m.group(1), errors="coerce")
        if pd.notna(dt):
            last_dt = dt.strftime("%Y-%m-%d")
            return last_dt
    return (date.today() - timedelta(days=1)).isoformat()


def _is_total_summary_row(row_vals: list[str]) -> bool:
    for cell in row_vals[:2]:
        c = str(cell or "").strip().lower()
        if c == "total" or c.startswith("total:") or c.startswith("total -"):
            return True
    return False


def _col_lookup(headers: list[str], kind: str) -> dict[str, int]:
    norm_hdrs = [_norm_col(h) for h in headers]
    mapping: dict[str, int] = {}
    for canonical, aliases in _CSV_ALIASES[kind].items():
        for alias in aliases:
            if alias in norm_hdrs:
                mapping[canonical] = norm_hdrs.index(alias)
                break
    return mapping


def _mirror_campaigns_to_channel_spend(root: Path, campaign_rows: list[dict[str, Any]], source: str = "google_ads_csv", fallback_date: str = "") -> Path:
    """Write normalized Google Ads campaign rows to inputs/channel_spend_google_ads.csv."""
    root = Path(root)
    spend_rows: list[dict[str, Any]] = []
    default_dt = fallback_date or (date.today() - timedelta(days=1)).isoformat()
    for r in campaign_rows:
        dt = str(r.get("date") or "").strip() or default_dt
        cname = str(r.get("campaign") or "").strip()
        cid = str(r.get("campaign_id") or "").strip()
        if not cid and cname:
            cid = "gcsv_" + hashlib.sha1(cname.encode("utf-8")).hexdigest()[:8]
        spend_rows.append({
            "date": dt,
            "channel": "google_ads",
            "campaign_id": cid,
            "campaign": cname,
            "spend": round(_parse_num(r.get("spend")), 2),
            "clicks": round(_parse_num(r.get("clicks")), 2),
            "conversions": round(_parse_num(r.get("conversions")), 2),
            "conversion_value": round(_parse_num(r.get("conversion_value")), 2),
            "source": source,
        })
    target = root / ad_channels.GOOGLE_FILE
    _write_csv_atomic(target, ad_channels.SPEND_COLUMNS, spend_rows)
    return target


def import_google_csv(root: Path, kind: str, csv_text: str) -> dict[str, Any]:
    """Import & normalize a Google Ads UI CSV export into inputs/google_ads/<kind>.csv."""
    root = Path(root)
    k = str(kind or "").strip().lower()
    if k not in CSV_KINDS:
        raise ValueError(f"Unsupported Google Ads CSV kind {kind!r}; expected one of {', '.join(CSV_KINDS)}")
    if not str(csv_text or "").strip():
        raise ValueError("csv_text is required and cannot be empty")

    headers, raw_rows, banners = _detect_header_and_rows(csv_text, k)
    norm_hdrs = [_norm_col(h) for h in headers]
    col_map = _col_lookup(headers, k)

    # Validate minimum meaningful column presence per kind
    if k == "campaigns" and ("campaign" not in col_map and "spend" not in col_map):
        raise ValueError(f"Campaigns CSV missing expected columns (Campaign / Cost). Found: {headers}")
    if k == "search_terms" and "search_term" not in col_map:
        raise ValueError(f"Search Terms CSV missing 'Search term' column. Found: {headers}")
    if k == "keywords" and "keyword" not in col_map:
        raise ValueError(f"Keywords CSV missing 'Keyword' column. Found: {headers}")
    if k == "ads_assets":
        has_hl_cols = any(re.fullmatch(r"(?:headline|h)_?\d+", h) for h in norm_hdrs)
        if "headlines" not in col_map and not has_hl_cols and "descriptions" not in col_map:
            raise ValueError(f"Ads Assets CSV missing Headlines / Descriptions columns. Found: {headers}")
    if k == "feed" and "title" not in col_map:
        raise ValueError(f"Merchant Feed CSV missing 'title' column. Found: {headers}")

    ctx = _load_brand_context(root)
    brand_tokens = ctx.get("brand_tokens") or []

    def _cell(row: list[str], field: str) -> str:
        idx = col_map.get(field)
        if idx is None or idx >= len(row):
            return ""
        return str(row[idx] or "").strip()

    out_rows: list[dict[str, Any]] = []
    fallback_dt = _extract_date_from_banners(banners)

    if k == "campaigns":
        is_micros = col_map.get("spend") is not None and norm_hdrs[col_map["spend"]] == "cost_micros"
        for row in raw_rows:
            if not any(str(c).strip() for c in row) or _is_total_summary_row(row):
                continue
            raw_dt = _cell(row, "date")
            dt_str = ""
            if raw_dt:
                parsed_dt = pd.to_datetime(raw_dt, errors="coerce")
                if pd.notna(parsed_dt):
                    dt_str = parsed_dt.strftime("%Y-%m-%d")
            if not dt_str:
                dt_str = fallback_dt
            cname = _cell(row, "campaign")
            if not cname:
                continue
            cid = _cell(row, "campaign_id") or ("gcsv_" + hashlib.sha1(cname.encode("utf-8")).hexdigest()[:8])
            ctype = _classify_campaign_type(cname, _cell(row, "campaign_type"), brand_tokens)
            spend = _parse_num(_cell(row, "spend"))
            if is_micros:
                spend = spend / 1e6
            impr = int(round(_parse_num(_cell(row, "impressions"))))
            clicks = int(round(_parse_num(_cell(row, "clicks"))))
            conv = round(_parse_num(_cell(row, "conversions")), 2)
            conv_val = round(_parse_num(_cell(row, "conversion_value")), 2)
            out_rows.append({
                "date": dt_str,
                "campaign_id": cid,
                "campaign": cname,
                "campaign_type": ctype,
                "spend": round(spend, 2),
                "impressions": impr,
                "clicks": clicks,
                "conversions": conv,
                "conversion_value": conv_val,
            })
        out_cols = _CAMPAIGN_COLUMNS

    elif k == "search_terms":
        for row in raw_rows:
            if not any(str(c).strip() for c in row) or _is_total_summary_row(row):
                continue
            st = _cell(row, "search_term")
            if not st:
                continue
            impr = int(round(_parse_num(_cell(row, "impressions"))))
            clicks = int(round(_parse_num(_cell(row, "clicks"))))
            raw_ctr = _cell(row, "ctr")
            ctr = round(_parse_num(raw_ctr), 2) if raw_ctr else (round(clicks * 100.0 / impr, 2) if impr > 0 else 0.0)
            out_rows.append({
                "search_term": st,
                "match_type": _cell(row, "match_type") or "broad",
                "campaign": _cell(row, "campaign"),
                "ad_group": _cell(row, "ad_group"),
                "impressions": impr,
                "clicks": clicks,
                "ctr": ctr,
                "spend": round(_parse_num(_cell(row, "spend")), 2),
                "conversions": round(_parse_num(_cell(row, "conversions")), 2),
                "conversion_value": round(_parse_num(_cell(row, "conversion_value")), 2),
            })
        out_cols = _SEARCH_TERM_COLUMNS

    elif k == "keywords":
        for row in raw_rows:
            if not any(str(c).strip() for c in row) or _is_total_summary_row(row):
                continue
            kw = _cell(row, "keyword")
            if not kw:
                continue
            qs = _parse_opt_int(_cell(row, "quality_score"))
            out_rows.append({
                "keyword": kw,
                "match_type": _cell(row, "match_type") or "phrase",
                "campaign": _cell(row, "campaign"),
                "ad_group": _cell(row, "ad_group"),
                "status": _cell(row, "status") or "enabled",
                "quality_score": "" if qs is None else str(qs),
                "max_cpc": round(_parse_num(_cell(row, "max_cpc")), 2),
                "impressions": int(round(_parse_num(_cell(row, "impressions")))),
                "clicks": int(round(_parse_num(_cell(row, "clicks")))),
                "spend": round(_parse_num(_cell(row, "spend")), 2),
                "conversions": round(_parse_num(_cell(row, "conversions")), 2),
                "conversion_value": round(_parse_num(_cell(row, "conversion_value")), 2),
            })
        out_cols = _KEYWORD_COLUMNS

    elif k == "ads_assets":
        # Collect numbered Headline 1..15 and Description 1..4 columns if present
        hl_indices: list[tuple[int, int]] = []
        desc_indices: list[tuple[int, int]] = []
        for idx, hname in enumerate(norm_hdrs):
            m_h = re.fullmatch(r"(?:headline|h)_?(\d+)", hname)
            if m_h:
                hl_indices.append((int(m_h.group(1)), idx))
            m_d = re.fullmatch(r"(?:description|d)_?(\d+)", hname)
            if m_d:
                desc_indices.append((int(m_d.group(1)), idx))
        hl_indices.sort()
        desc_indices.sort()

        for row in raw_rows:
            if not any(str(c).strip() for c in row) or _is_total_summary_row(row):
                continue
            hl_list: list[str] = []
            raw_hl = _cell(row, "headlines")
            if raw_hl:
                for part in re.split(r"\s*\|\s*|\n+", raw_hl):
                    p = part.strip()
                    if p and p != "--" and p not in hl_list:
                        hl_list.append(p)
            for _, idx in hl_indices:
                if idx < len(row):
                    val = str(row[idx] or "").strip()
                    if val and val != "--" and val not in hl_list:
                        hl_list.append(val)

            desc_list: list[str] = []
            raw_desc = _cell(row, "descriptions")
            if raw_desc:
                for part in re.split(r"\s*\|\s*|\n+", raw_desc):
                    p = part.strip()
                    if p and p != "--" and p not in desc_list:
                        desc_list.append(p)
            for _, idx in desc_indices:
                if idx < len(row):
                    val = str(row[idx] or "").strip()
                    if val and val != "--" and val not in desc_list:
                        desc_list.append(val)

            if not hl_list and not desc_list:
                continue

            out_rows.append({
                "campaign": _cell(row, "campaign"),
                "ad_group": _cell(row, "ad_group"),
                "ad_type": _cell(row, "ad_type") or "Responsive search ad",
                "headlines": " | ".join(hl_list),
                "descriptions": " | ".join(desc_list),
                "final_url": _cell(row, "final_url"),
                "ad_strength": _cell(row, "ad_strength"),
                "impressions": int(round(_parse_num(_cell(row, "impressions")))),
                "clicks": int(round(_parse_num(_cell(row, "clicks")))),
                "spend": round(_parse_num(_cell(row, "spend")), 2),
                "conversions": round(_parse_num(_cell(row, "conversions")), 2),
                "conversion_value": round(_parse_num(_cell(row, "conversion_value")), 2),
            })
        out_cols = _ADS_ASSET_COLUMNS

    else:  # feed
        for row in raw_rows:
            if not any(str(c).strip() for c in row) or _is_total_summary_row(row):
                continue
            title = _cell(row, "title")
            if not title:
                continue
            pid = _cell(row, "id") or ("sku_" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:8])
            out_rows.append({
                "id": pid,
                "title": title,
                "price": _cell(row, "price"),
                "availability": _cell(row, "availability") or "in_stock",
                "condition": _cell(row, "condition") or "new",
                "gtin": _cell(row, "gtin"),
                "brand": _cell(row, "brand") or ctx.get("brand_name") or "",
                "product_type": _cell(row, "product_type"),
                "status": _cell(row, "status") or "active",
            })
        out_cols = _FEED_COLUMNS

    target_csv = _inputs_dir(root) / f"{k}.csv"
    _write_csv_atomic(target_csv, out_cols, out_rows)

    db_sync: dict[str, Any] | None = None
    if k == "campaigns":
        _mirror_campaigns_to_channel_spend(root, out_rows, source="google_ads_csv", fallback_date=fallback_dt)
        db_sync = _sync_channel_spend_duckdb(root)

    _persist_desk_state(root)

    return _clean_obj({
        "ok": True,
        "kind": k,
        "rows": len(out_rows),
        "columns": out_cols,
        "path": f"inputs/google_ads/{k}.csv",
        "warehouse": db_sync,
        "status": get_connection_status(root),
    })


# ------------------------------------------------------------------ 3. Google Ads API Sync (Read-Only GAQL)

_SEARCH_TERMS_GAQL = (
    "SELECT search_term_view.search_term, segments.search_term_match_type, campaign.name, ad_group.name, "
    "metrics.impressions, metrics.clicks, metrics.ctr, metrics.cost_micros, metrics.conversions, metrics.conversions_value "
    "FROM search_term_view WHERE segments.date BETWEEN '{since}' AND '{until}'"
)
_ADS_ASSETS_GAQL = (
    "SELECT campaign.name, ad_group.name, ad_group_ad.ad.type, "
    "ad_group_ad.ad.responsive_search_ad.headlines, ad_group_ad.ad.responsive_search_ad.descriptions, "
    "ad_group_ad.ad.final_urls, ad_group_ad.ad_strength, "
    "metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions, metrics.conversions_value "
    "FROM ad_group_ad WHERE segments.date BETWEEN '{since}' AND '{until}'"
)


def _gaql_query_all(url: str, headers: dict[str, str], query: str, transport: ad_channels.Transport) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    token: str | None = None
    pages = 0
    while True:
        body: dict[str, Any] = {"query": query}
        if token:
            body["pageToken"] = token
        resp = transport("POST", url, headers, body)
        rows.extend(resp.get("results") or [])
        token = resp.get("nextPageToken")
        pages += 1
        if not token or pages >= 100:
            break
    return rows


def sync_google_ads(root: Path, transport: ad_channels.Transport | None = None, today: date | None = None) -> dict[str, Any]:
    """Read-only GAQL sync when .env keys + customer_id are configured (supports offline mocked transport)."""
    root = Path(root)
    today = today or date.today()
    conn_status = get_connection_status(root)
    keys = env_util.load_env(root, allow_workspace_fallback=False)
    missing_env = [k for k in ad_channels.GOOGLE_ENV if not keys.get(k)]

    try:
        blk = ad_channels.config(root)
        g_cfg = blk.get("google_ads") if isinstance(blk.get("google_ads"), dict) else {}
    except Exception:
        g_cfg = {}

    customer_id = str(g_cfg.get("customer_id") or "").strip()
    cust_digits = re.sub(r"\D", "", customer_id)

    if missing_env or not cust_digits:
        return _clean_obj({
            "ok": False,
            "status": conn_status,
            "missing_env": missing_env,
            "missing_customer_id": not bool(cust_digits),
            "reason": "Missing Google Ads API credentials or customer_id. Configure .env + customer_id or import CSVs directly.",
        })

    tx = transport or ad_channels._http
    version = str(g_cfg.get("api_version") or ad_channels.GOOGLE_API_VERSION)
    since, until = ad_channels.google_window(root, g_cfg, today)

    captured_camp_raw: list[dict[str, Any]] = []

    def _capturing_tx(method: str, url: str, headers: dict, body: dict | None) -> dict:
        resp = tx(method, url, headers, body)
        if "googleAds:search" in str(url) and isinstance(resp, dict):
            captured_camp_raw.extend(resp.get("results") or [])
        return resp

    pull_res = ad_channels.pull_google_ads(
        root,
        customer_id,
        keys,
        since,
        until,
        transport=_capturing_tx,
        version=version,
    )

    # Update pull cursor state cleanly
    state_p = root / ad_channels.STATE_FILE
    state_obj = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else {}
    state_obj["google_ads_until"] = str(until)
    state_p.parent.mkdir(parents=True, exist_ok=True)
    state_p.write_text(json.dumps(state_obj, indent=2), encoding="utf-8")

    # Index optional impressions / channelType returned in GAQL results
    extra_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for x in captured_camp_raw:
        seg = x.get("segments") or {}
        c = x.get("campaign") or {}
        m = x.get("metrics") or {}
        k_pair = (str(seg.get("date") or ""), str(c.get("id") or ""))
        extra_by_key[k_pair] = {
            "impressions": m.get("impressions"),
            "channel_type": c.get("advertisingChannelType") or c.get("advertising_channel_type") or "",
        }

    # Mirror channel_spend_google_ads.csv into inputs/google_ads/campaigns.csv
    ctx = _load_brand_context(root)
    brand_tokens = ctx.get("brand_tokens") or []
    cs_rows = _read_csv_dicts(root / ad_channels.GOOGLE_FILE)
    camp_rows: list[dict[str, Any]] = []
    for r in cs_rows:
        dt = str(r.get("date") or "")
        cid = str(r.get("campaign_id") or "")
        cname = str(r.get("campaign") or "").strip()
        ex = extra_by_key.get((dt, cid)) or {}
        imp_raw = ex.get("impressions")
        imp_val: Any = int(round(_parse_num(imp_raw))) if imp_raw not in (None, "") else ""
        camp_rows.append({
            "date": dt,
            "campaign_id": cid,
            "campaign": cname,
            "campaign_type": _classify_campaign_type(cname, str(ex.get("channel_type") or ""), brand_tokens),
            "spend": round(_parse_num(r.get("spend")), 2),
            "impressions": imp_val,
            "clicks": int(round(_parse_num(r.get("clicks")))),
            "conversions": round(_parse_num(r.get("conversions")), 2),
            "conversion_value": round(_parse_num(r.get("conversion_value")), 2),
        })
    if camp_rows:
        _write_csv_atomic(_inputs_dir(root) / "campaigns.csv", _CAMPAIGN_COLUMNS, camp_rows)

    # Optional search_term_view & ad_group_ad pulls (fail-soft if transport only mocks campaigns)
    st_written = 0
    ad_written = 0
    try:
        tok = ad_channels.access_token(keys, tx)
        headers = {
            "Authorization": f"Bearer {tok}",
            "developer-token": keys["GOOGLE_ADS_DEVELOPER_TOKEN"],
            "Content-Type": "application/json",
        }
        if keys.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID"):
            headers["login-customer-id"] = re.sub(r"\D", "", keys["GOOGLE_ADS_LOGIN_CUSTOMER_ID"])
        url = f"https://googleads.googleapis.com/{version}/customers/{cust_digits}/googleAds:search"

        try:
            st_raw = _gaql_query_all(url, headers, _SEARCH_TERMS_GAQL.format(since=since, until=until), tx)
            st_norm: list[dict[str, Any]] = []
            for x in st_raw:
                stv = x.get("searchTermView") or x.get("search_term_view") or {}
                term = str(stv.get("searchTerm") or stv.get("search_term") or "").strip()
                if not term:
                    continue
                m = x.get("metrics") or {}
                seg = x.get("segments") or {}
                camp = x.get("campaign") or {}
                ag = x.get("adGroup") or x.get("ad_group") or {}
                impr = int(round(_parse_num(m.get("impressions"))))
                clicks = int(round(_parse_num(m.get("clicks"))))
                ctr_raw = _parse_num(m.get("ctr"))
                ctr_pct = round(ctr_raw * 100.0, 2) if 0 < ctr_raw <= 1.0 else (round(ctr_raw, 2) if ctr_raw else (round(clicks * 100.0 / impr, 2) if impr > 0 else 0.0))
                st_norm.append({
                    "search_term": term,
                    "match_type": str(seg.get("searchTermMatchType") or seg.get("search_term_match_type") or "broad").lower(),
                    "campaign": str(camp.get("name") or ""),
                    "ad_group": str(ag.get("name") or ""),
                    "impressions": impr,
                    "clicks": clicks,
                    "ctr": ctr_pct,
                    "spend": round(_parse_num(m.get("costMicros") or m.get("cost_micros")) / 1e6, 2),
                    "conversions": round(_parse_num(m.get("conversions")), 2),
                    "conversion_value": round(_parse_num(m.get("conversionsValue") or m.get("conversions_value")), 2),
                })
            if st_norm:
                _write_csv_atomic(_inputs_dir(root) / "search_terms.csv", _SEARCH_TERM_COLUMNS, st_norm)
                st_written = len(st_norm)
        except Exception:
            pass

        try:
            ad_raw = _gaql_query_all(url, headers, _ADS_ASSETS_GAQL.format(since=since, until=until), tx)
            ad_norm: list[dict[str, Any]] = []
            for x in ad_raw:
                aga = x.get("adGroupAd") or x.get("ad_group_ad") or {}
                ad = aga.get("ad") or {}
                rsa = ad.get("responsiveSearchAd") or ad.get("responsive_search_ad") or {}
                hl_items = rsa.get("headlines") or []
                desc_items = rsa.get("descriptions") or []
                hls = [str(it.get("text") if isinstance(it, dict) else it).strip() for it in hl_items if str(it.get("text") if isinstance(it, dict) else it).strip()]
                descs = [str(it.get("text") if isinstance(it, dict) else it).strip() for it in desc_items if str(it.get("text") if isinstance(it, dict) else it).strip()]
                if not hls and not descs:
                    continue
                m = x.get("metrics") or {}
                camp = x.get("campaign") or {}
                ag = x.get("adGroup") or x.get("ad_group") or {}
                furls = ad.get("finalUrls") or ad.get("final_urls") or []
                ad_norm.append({
                    "campaign": str(camp.get("name") or ""),
                    "ad_group": str(ag.get("name") or ""),
                    "ad_type": str(ad.get("type") or "RESPONSIVE_SEARCH_AD"),
                    "headlines": " | ".join(hls),
                    "descriptions": " | ".join(descs),
                    "final_url": str(furls[0] if furls else ""),
                    "ad_strength": str(aga.get("adStrength") or aga.get("ad_strength") or ""),
                    "impressions": int(round(_parse_num(m.get("impressions")))),
                    "clicks": int(round(_parse_num(m.get("clicks")))),
                    "spend": round(_parse_num(m.get("costMicros") or m.get("cost_micros")) / 1e6, 2),
                    "conversions": round(_parse_num(m.get("conversions")), 2),
                    "conversion_value": round(_parse_num(m.get("conversionsValue") or m.get("conversions_value")), 2),
                })
            if ad_norm:
                _write_csv_atomic(_inputs_dir(root) / "ads_assets.csv", _ADS_ASSET_COLUMNS, ad_norm)
                ad_written = len(ad_norm)
        except Exception:
            pass
    except Exception:
        pass

    db_sync = _sync_channel_spend_duckdb(root)
    _persist_desk_state(root)

    return _clean_obj({
        "ok": True,
        "pull": pull_res,
        "campaigns_rows": len(camp_rows),
        "search_terms_rows": st_written,
        "ads_assets_rows": ad_written,
        "warehouse": db_sync,
        "status": get_connection_status(root),
    })


# ------------------------------------------------------------------ 4. Overview & Revenue Scope

def _load_store_context(root: Path, frm: str | None, to: str | None) -> tuple[dict[str, Any], str, str]:
    """Pull canonical Store context via api.today safely (never fails on empty warehouse)."""
    from core.console import api

    root = Path(root)
    db_path = root / "warehouse.duckdb"
    t: dict[str, Any] = {}
    if db_path.is_file():
        try:
            t = api.today(root, frm, to)
        except Exception:
            t = {}

    if t and t.get("from") and t.get("to") and str(t.get("from")) != "None" and str(t.get("to")) != "None":
        frm_used = str(t["from"])[:10]
        to_used = str(t["to"])[:10]
    else:
        # Determine fallback window from local Google/GA4/Orders dates
        candidates: list[str] = []
        for r in _read_csv_dicts(_inputs_dir(root) / "campaigns.csv"):
            d = str(r.get("date") or "")[:10]
            if d:
                candidates.append(d)
        if db_path.is_file():
            con = None
            try:
                con = _ro(db_path)
                for s, tbl in (("safe", "orders_daily"), ("main", "channel_spend"), ("ga4", "traffic_daily")):
                    if _has_table(con, s, tbl):
                        row = con.execute(f"SELECT max(CAST(date AS DATE)) FROM {s}.{tbl}").fetchone()
                        if row and row[0] is not None:
                            candidates.append(str(row[0])[:10])
            except Exception:
                pass
            finally:
                if con is not None:
                    con.close()
        to_used = str(to)[:10] if to else (max(candidates) if candidates else (date.today() - timedelta(days=1)).isoformat())
        frm_used = str(frm)[:10] if frm else (date.fromisoformat(to_used) - timedelta(days=29)).isoformat()

    st = t.get("store") or {}
    st_rev = st.get("revenue")
    st_gp = st.get("gross_profit")
    st_ord = st.get("orders")
    st_mer = st.get("mer")
    st_aov = st.get("aov")
    be_roas = t.get("breakeven_roas")

    # Fallback store daily read if api.today had no Meta rows
    if st_rev is None and db_path.is_file():
        con = None
        try:
            con = _ro(db_path)
            if _has_table(con, "safe", "orders_daily"):
                row = con.execute(
                    """
                    SELECT sum(revenue)::DOUBLE, sum(gross_profit)::DOUBLE, sum(orders)::BIGINT
                    FROM safe.orders_daily
                    WHERE CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                    """,
                    [frm_used, to_used],
                ).fetchone()
                if row and row[0] is not None:
                    st_rev = _round_opt(row[0], 0)
                    st_gp = _round_opt(row[1], 0) if row[1] is not None else None
                    st_ord = int(row[2] or 0)
                    st_aov = _round_opt(_div(st_rev, st_ord), 0)
        except Exception:
            pass
        finally:
            if con is not None:
                con.close()

    gm_ratio: float | None = None
    gm_source = "unavailable"
    if st_rev and st_gp is not None and float(st_rev) > 0:
        gm_ratio = float(st_gp) / float(st_rev)
        gm_source = "store_orders_daily"
    elif be_roas and float(be_roas) > 0:
        gm_ratio = 1.0 / float(be_roas)
        gm_source = "breakeven_roas"
    else:
        # Check brand_brain.json economics category_margins_pct.default
        bb_path = root / "brand_brain.json"
        if bb_path.is_file():
            try:
                bb = json.loads(bb_path.read_text(encoding="utf-8"))
                cm = ((bb.get("economics") or {}).get("category_margins_pct") or {}).get("default")
                if cm is not None and float(cm) > 0:
                    gm_ratio = float(cm) / 100.0
                    gm_source = "brand_brain_default_margin"
            except (OSError, ValueError, TypeError):
                pass

    return {
        "store_revenue": st_rev,
        "store_orders": st_ord,
        "store_gross_profit": st_gp,
        "store_mer": st_mer,
        "store_aov": st_aov,
        "gross_margin_ratio": round(gm_ratio, 4) if gm_ratio is not None else None,
        "gross_margin_source": gm_source,
        "breakeven_roas": _round_opt(be_roas, 2) if be_roas is not None else (round(1.0 / gm_ratio, 2) if gm_ratio else None),
    }, frm_used, to_used


def _load_google_campaign_rows(root: Path, frm_used: str, to_used: str, brand_tokens: list[str]) -> tuple[list[dict[str, Any]], bool]:
    """Load Google Ads campaign rows from inputs/google_ads/campaigns.csv or main.channel_spend/ad_channels."""
    root = Path(root)
    camp_csv = _inputs_dir(root) / "campaigns.csv"
    raw = _read_csv_dicts(camp_csv)
    if raw:
        rows: list[dict[str, Any]] = []
        for r in raw:
            dt = str(r.get("date") or "")[:10]
            if dt and (dt < frm_used or dt > to_used):
                continue
            cname = str(r.get("campaign") or "").strip()
            ctype = _classify_campaign_type(cname, r.get("campaign_type", ""), brand_tokens)
            raw_impr = str(r.get("impressions") or "").strip()
            rows.append({
                "date": dt or to_used,
                "campaign_id": str(r.get("campaign_id") or ""),
                "campaign": cname,
                "campaign_type": ctype,
                "spend": _parse_num(r.get("spend")),
                "impressions": _parse_num(raw_impr) if raw_impr else None,
                "clicks": _parse_num(r.get("clicks")),
                "conversions": _parse_num(r.get("conversions")),
                "conversion_value": _parse_num(r.get("conversion_value")),
            })
        return rows, True

    # Fallback: main.channel_spend in DuckDB
    db_path = root / "warehouse.duckdb"
    if db_path.is_file():
        con = None
        try:
            con = _ro(db_path)
            if _has_table(con, "main", "channel_spend"):
                db_rows = con.execute(
                    """
                    SELECT strftime(CAST(date AS DATE), '%Y-%m-%d') AS dt,
                           coalesce(campaign_id, '') AS cid,
                           coalesce(campaign, '') AS cname,
                           coalesce(spend, 0.0)::DOUBLE AS spend,
                           coalesce(clicks, 0.0)::DOUBLE AS clicks,
                           coalesce(conversions, 0.0)::DOUBLE AS conv,
                           coalesce(conversion_value, 0.0)::DOUBLE AS conv_val
                    FROM main.channel_spend
                    WHERE lower(coalesce(channel, '')) = 'google_ads'
                      AND CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                    """,
                    [frm_used, to_used],
                ).fetchall()
                if db_rows:
                    out = []
                    for dt, cid, cname, sp, cl, cv, cv_val in db_rows:
                        out.append({
                            "date": str(dt or to_used),
                            "campaign_id": str(cid or ""),
                            "campaign": str(cname or "Google Ads Campaign"),
                            "campaign_type": _classify_campaign_type(str(cname or ""), "", brand_tokens),
                            "spend": float(sp or 0.0),
                            "impressions": None,
                            "clicks": float(cl or 0.0),
                            "conversions": float(cv or 0.0),
                            "conversion_value": float(cv_val or 0.0),
                        })
                    return out, False
        except Exception:
            pass
        finally:
            if con is not None:
                con.close()

    # Fallback: ad_channels.spend_rows (channel_spend_google_ads.csv or channel_spend.csv)
    try:
        df = ad_channels.spend_rows(root)
    except Exception:
        df = pd.DataFrame()
    if df is not None and not df.empty:
        df = df[df["channel"].astype(str).str.lower() == "google_ads"].copy()
        if not df.empty:
            df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
            sub = df[(df["date"] >= frm_used) & (df["date"] <= to_used)]
            out = []
            for _, r in sub.iterrows():
                cname = str(r.get("campaign") or "Google Ads Campaign")
                out.append({
                    "date": str(r.get("date") or to_used),
                    "campaign_id": str(r.get("campaign_id") or ""),
                    "campaign": cname,
                    "campaign_type": _classify_campaign_type(cname, "", brand_tokens),
                    "spend": _parse_num(r.get("spend")),
                    "impressions": None,
                    "clicks": _parse_num(r.get("clicks")),
                    "conversions": _parse_num(r.get("conversions")),
                    "conversion_value": _parse_num(r.get("conversion_value")),
                })
            return out, False

    return [], False


def _load_saved_negatives(root: Path) -> list[dict[str, Any]]:
    data = _read_json(_desk_dir(root) / "negative_keywords.json", {})
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data["items"]
    if isinstance(data, list):
        return data
    return []


def get_overview(
    root: Path,
    frm: str | None = None,
    to: str | None = None,
    revenue_mode: str = "platform",
) -> dict[str, Any]:
    """Return Google Ads Media Buying Desk overview (strict zero-confounding truth gate)."""
    root = Path(root)
    rmode = str(revenue_mode or "platform").strip().lower()
    if rmode not in REVENUE_MODES:
        raise ValueError(f"revenue_mode must be one of {', '.join(REVENUE_MODES)}")

    conn = get_connection_status(root)
    store_ctx, frm_used, to_used = _load_store_context(root, frm, to)
    ga4_bridge = _read_ga4_telemetry(root, frm_used=frm_used, to_used=to_used)
    ctx_bb = _load_brand_context(root)

    # Coherence & Creative Google Desk summaries
    try:
        coh_all = coherence.cross_desk_summary(root)
        coherence_summary = coh_all.get("coherence") or {}
    except Exception:
        coherence_summary = {}

    google_copy = _read_json(root / "outputs" / "creative_desk" / "google_copy.json", {})
    handoff_data = _read_json(_desk_dir(root) / "creative_handoff.json", {})
    creative_google_summary = {
        "packs_count": len(google_copy.get("packs") or []) if isinstance(google_copy, dict) else 0,
        "items_count": len(google_copy.get("items") or []) if isinstance(google_copy, dict) else 0,
        "handoffs_count": len(handoff_data.get("handoffs") or []) if isinstance(handoff_data, dict) else 0,
    }

    has_google = bool(conn["has_google_ads"])
    rows, has_impr_source = _load_google_campaign_rows(root, frm_used, to_used, ctx_bb.get("brand_tokens") or []) if has_google else ([], False)

    if not has_google or not rows:
        kpis = {
            "spend": None,
            "impressions": None,
            "clicks": None,
            "conversions": None,
            "conversion_value": None,
            "roas": None,
            "poas": None,
            "cpc": None,
            "ctr": None,
            "cpa": None,
            "margin_adjusted_profit": None,
            "display_revenue": store_ctx["store_revenue"] if rmode == "overall" else None,
            "display_roas": None,
        }
        empty_guide = {
            "title": "Connect Google Ads or import reports to unlock live KPIs" if conn["status"] == "not_connected" else "GA4 Search telemetry detected; link Google Ads for spend and ROAS",
            "steps": [
                {"id": "api", "label": "Connect Google Ads API", "detail": "Save your Customer ID and add read-only OAuth credentials in .env."},
                {"id": "csv", "label": "Import Google Ads CSVs", "detail": "Upload Campaigns, Search Terms, Keywords, RSA Assets, or Merchant Feed exports."},
                {"id": "ga4", "label": "GA4 Search Bridge", "detail": "Use core.connect.ga4_ingest for sitewide and Google Search landing page conversion rates."},
                {"id": "brain", "label": "Pre-Launch Brand Brain Tools", "detail": "Generate 4-Tier Keyword Blueprints, audit RSA Headlines, and optimize 70-char Feed Titles offline."},
            ],
        }
        return _clean_obj({
            "brand": root.name,
            "status": conn["status"],
            "has_google_ads": has_google,
            "has_ga4": conn["has_ga4"],
            "from": frm_used,
            "to": to_used,
            "revenue_mode": rmode,
            "connection": conn,
            "kpis": kpis,
            "campaigns": [],
            "series": [],
            "brand_vs_nonbrand": None,
            "retail_stack": [],
            "store_context": store_ctx,
            "ga4_bridge": ga4_bridge,
            "coherence_summary": coherence_summary,
            "creative_google_summary": creative_google_summary,
            "empty_state_guide": empty_guide,
        })

    # Connected with real Google Ads campaign / spend rows
    tot_spend = sum(float(r["spend"] or 0.0) for r in rows)
    has_impr = has_impr_source and any(r.get("impressions") is not None for r in rows)
    tot_impr = sum(float(r["impressions"] or 0.0) for r in rows) if has_impr else None
    tot_clicks = sum(float(r["clicks"] or 0.0) for r in rows)
    tot_conv = sum(float(r["conversions"] or 0.0) for r in rows)
    tot_val = sum(float(r["conversion_value"] or 0.0) for r in rows)

    gm_ratio = store_ctx.get("gross_margin_ratio")
    g_gp = (tot_val * float(gm_ratio)) if gm_ratio is not None else None
    roas = _round_opt(_div(tot_val, tot_spend), 2)
    poas = _round_opt(_div(g_gp, tot_spend), 2) if g_gp is not None else None
    margin_adj_profit = _round_opt(g_gp - tot_spend, 2) if g_gp is not None else None
    cpc = _round_opt(_div(tot_spend, tot_clicks), 2)
    ctr = _round_opt(_div(tot_clicks * 100.0, tot_impr), 2) if tot_impr is not None else None
    cpa = _round_opt(_div(tot_spend, tot_conv), 2)

    if rmode == "overall":
        disp_rev = store_ctx.get("store_revenue")
        disp_roas = _round_opt(_div(disp_rev, tot_spend), 2) if disp_rev is not None else None
    else:
        disp_rev = _round_opt(tot_val, 2)
        disp_roas = roas

    kpis = {
        "spend": _round_opt(tot_spend, 2),
        "impressions": int(round(tot_impr)) if tot_impr is not None else None,
        "clicks": int(round(tot_clicks)),
        "conversions": _round_opt(tot_conv, 2),
        "conversion_value": _round_opt(tot_val, 2),
        "roas": roas,
        "poas": poas,
        "cpc": cpc,
        "ctr": ctr,
        "cpa": cpa,
        "margin_adjusted_profit": margin_adj_profit,
        "display_revenue": disp_rev,
        "display_roas": disp_roas,
    }

    # Campaign aggregation
    camp_agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r["campaign_id"], r["campaign"], r["campaign_type"])
        cur = camp_agg.setdefault(key, {
            "campaign_id": r["campaign_id"],
            "campaign": r["campaign"],
            "campaign_type": r["campaign_type"],
            "scope": "brand" if r["campaign_type"] == "search_brand" else "non_brand",
            "spend": 0.0,
            "impressions": 0.0 if has_impr else None,
            "clicks": 0.0,
            "conversions": 0.0,
            "conversion_value": 0.0,
        })
        cur["spend"] += float(r["spend"] or 0.0)
        if has_impr and r.get("impressions") is not None:
            cur["impressions"] = (cur["impressions"] or 0.0) + float(r["impressions"] or 0.0)
        cur["clicks"] += float(r["clicks"] or 0.0)
        cur["conversions"] += float(r["conversions"] or 0.0)
        cur["conversion_value"] += float(r["conversion_value"] or 0.0)

    campaigns: list[dict[str, Any]] = []
    for cur in sorted(camp_agg.values(), key=lambda x: -x["spend"]):
        sp = cur["spend"]
        imp = cur["impressions"]
        cl = cur["clicks"]
        cv = cur["conversions"]
        cv_val = cur["conversion_value"]
        campaigns.append({
            "campaign_id": cur["campaign_id"],
            "campaign": cur["campaign"],
            "campaign_type": cur["campaign_type"],
            "scope": cur["scope"],
            "spend": _round_opt(sp, 2),
            "impressions": int(round(imp)) if imp is not None else None,
            "clicks": int(round(cl)),
            "conversions": _round_opt(cv, 2),
            "conversion_value": _round_opt(cv_val, 2),
            "roas": _round_opt(_div(cv_val, sp), 2),
            "cpc": _round_opt(_div(sp, cl), 2),
            "ctr": _round_opt(_div(cl * 100.0, imp), 2) if imp is not None else None,
            "cpa": _round_opt(_div(sp, cv), 2),
            "spend_share_pct": _round_opt(_div(sp * 100.0, tot_spend), 1),
            "conversion_share_pct": _round_opt(_div(cv * 100.0, tot_conv), 1),
        })

    # Daily series
    day_agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        dt = r["date"]
        cur = day_agg.setdefault(dt, {"spend": 0.0, "impressions": 0.0 if has_impr else None, "clicks": 0.0, "conversions": 0.0, "conversion_value": 0.0})
        cur["spend"] += float(r["spend"] or 0.0)
        if has_impr and r.get("impressions") is not None:
            cur["impressions"] = (cur["impressions"] or 0.0) + float(r["impressions"] or 0.0)
        cur["clicks"] += float(r["clicks"] or 0.0)
        cur["conversions"] += float(r["conversions"] or 0.0)
        cur["conversion_value"] += float(r["conversion_value"] or 0.0)

    ga4_daily = ga4_bridge.get("daily_search_sessions") or {}
    series = []
    for dt in sorted(day_agg):
        d = day_agg[dt]
        series.append({
            "date": dt,
            "spend": _round_opt(d["spend"], 2),
            "impressions": int(round(d["impressions"])) if d["impressions"] is not None else None,
            "clicks": int(round(d["clicks"])),
            "conversions": _round_opt(d["conversions"], 2),
            "conversion_value": _round_opt(d["conversion_value"], 2),
            "roas": _round_opt(_div(d["conversion_value"], d["spend"]), 2),
            "ga4_search_sessions": ga4_daily.get(dt),
        })

    # Brand vs Non-Brand split & cannibalisation check
    b_camps = [c for c in campaigns if c["scope"] == "brand"]
    nb_camps = [c for c in campaigns if c["scope"] != "brand"]

    def _scope_rollup(subset: list[dict[str, Any]]) -> dict[str, Any]:
        sp = sum(float(x["spend"] or 0.0) for x in subset)
        cv = sum(float(x["conversions"] or 0.0) for x in subset)
        cv_val = sum(float(x["conversion_value"] or 0.0) for x in subset)
        return {
            "campaigns_count": len(subset),
            "spend": _round_opt(sp, 2) or 0.0,
            "spend_share_pct": _round_opt(_div(sp * 100.0, tot_spend), 1) or 0.0,
            "conversions": _round_opt(cv, 2) or 0.0,
            "conversion_share_pct": _round_opt(_div(cv * 100.0, tot_conv), 1) or 0.0,
            "conversion_value": _round_opt(cv_val, 2) or 0.0,
            "roas": _round_opt(_div(cv_val, sp), 2),
        }

    brand_split = _scope_rollup(b_camps)
    nonbrand_split = _scope_rollup(nb_camps)
    has_pmax = any(c["campaign_type"] == "pmax" for c in campaigns)
    saved_negs = _load_saved_negatives(root)
    has_brand_exclusions = any(
        "pmax" in str(n.get("campaign_scope") or "").lower()
        or "brand" in str(n.get("reason") or "").lower()
        or any(bt in str(n.get("term") or "").lower() for bt in (ctx_bb.get("brand_tokens") or []))
        for n in saved_negs
        if n.get("approved", True)
    )
    high_brand_share = (brand_split["conversion_share_pct"] or 0.0) > 35.0
    pmax_unprotected = has_pmax and not has_brand_exclusions
    cannibal_risk = bool(high_brand_share or pmax_unprotected)
    warnings_list: list[str] = []
    if high_brand_share:
        warnings_list.append(
            f"Brand search claims {brand_split['conversion_share_pct']}% of conversions on {brand_split['spend_share_pct']}% of spend; monitor incremental non-brand acquisition."
        )
    if pmax_unprotected:
        warnings_list.append(
            "Performance Max is running without saved Brand Exclusion negatives; PMax may absorb branded queries and inflate blended Google ROAS."
        )

    brand_vs_nonbrand = {
        "brand": brand_split,
        "non_brand": nonbrand_split,
        "has_pmax": has_pmax,
        "has_brand_exclusions": has_brand_exclusions,
        "cannibalization_risk": cannibal_risk,
        "warning": " ".join(warnings_list) if warnings_list else "Brand and Non-Brand campaigns are cleanly separated.",
    }

    # Four-Layer Retail Stack
    retail_stack: list[dict[str, Any]] = []
    for meta in _RETAIL_STACK_META:
        sub = [c for c in campaigns if c["campaign_type"] == meta["id"]]
        sp = sum(float(x["spend"] or 0.0) for x in sub)
        cv = sum(float(x["conversions"] or 0.0) for x in sub)
        cv_val = sum(float(x["conversion_value"] or 0.0) for x in sub)
        retail_stack.append({
            "bucket": meta["id"],
            "label": meta["label"],
            "role": meta["role"],
            "campaigns_count": len(sub),
            "spend": _round_opt(sp, 2) or 0.0,
            "spend_share_pct": _round_opt(_div(sp * 100.0, tot_spend), 1) or 0.0,
            "conversions": _round_opt(cv, 2) or 0.0,
            "conversion_value": _round_opt(cv_val, 2) or 0.0,
            "roas": _round_opt(_div(cv_val, sp), 2),
        })

    return _clean_obj({
        "brand": root.name,
        "status": conn["status"],
        "has_google_ads": True,
        "has_ga4": conn["has_ga4"],
        "from": frm_used,
        "to": to_used,
        "revenue_mode": rmode,
        "connection": conn,
        "kpis": kpis,
        "campaigns": campaigns,
        "series": series,
        "brand_vs_nonbrand": brand_vs_nonbrand,
        "retail_stack": retail_stack,
        "store_context": store_ctx,
        "ga4_bridge": ga4_bridge,
        "coherence_summary": coherence_summary,
        "creative_google_summary": creative_google_summary,
        "empty_state_guide": None,
    })


# ------------------------------------------------------------------ 5. Keywords, 4-Tier Intent, Negatives & Objection Mining

def _matches_waste(term_low: str) -> str | None:
    for w in _WASTE_TERMS:
        if re.search(rf"\b{re.escape(w)}\b", term_low):
            return w
    return None


def _classify_intent_tier(
    text: str,
    *,
    brand_tokens: list[str],
    competitors: list[str],
    product_tokens: set[str],
    spend: float = 0.0,
    conversions: float = 0.0,
    clicks: float = 0.0,
) -> tuple[str, str]:
    """Classify search term or keyword into PRD-06 4-Tier Intent Taxonomy + brand_defense / irrelevant_waste."""
    low = str(text or "").strip().lower()
    if not low:
        return "tier3_problem_aware", "Empty query"

    waste_hit = _matches_waste(low)
    if waste_hit:
        return "irrelevant_waste", f"Matches waste modifier '{waste_hit}'"

    if brand_tokens and any(re.search(rf"\b{re.escape(bt)}\b", low) for bt in brand_tokens if len(bt) >= 3):
        return "brand_defense", "Contains brand token"

    for comp in competitors:
        comp_low = comp.strip().lower()
        ctoks = [t for t in re.findall(r"[a-z0-9]{3,}", comp_low) if t not in _BRAND_STOPWORDS]
        if comp_low and (comp_low in low or any(re.search(rf"\b{re.escape(t)}\b", low) for t in ctoks)):
            return "tier4_competitor", f"Matches competitor '{comp}'"

    if _COMPARISON_RE.search(low):
        return "tier2_comparison", "Comparison or evaluation intent"

    if _PROBLEM_RE.search(low):
        return "tier3_problem_aware", "Problem-aware, gifting, or usage query"

    if _TRANSACTIONAL_RE.search(low):
        return "tier1_transactional", "High-intent transactional modifier"

    q_toks = set(re.findall(r"[a-z0-9]{3,}", low))
    if product_tokens and (q_toks & product_tokens):
        if spend >= 200 and conversions == 0 and clicks >= 5:
            return "irrelevant_waste", "High wasted spend with zero conversions"
        return "tier1_transactional", "Direct product / material attribute match"

    if spend > 0 and conversions == 0 and (spend >= 150 or clicks >= 5):
        return "irrelevant_waste", "Unprofitable spend with zero conversions"

    return "tier3_problem_aware", "Broad discovery query"


def _detect_objection(query: str, spend: float, impressions: float, conversions: float) -> dict[str, Any] | None:
    m = _OBJECTION_RE.search(str(query or ""))
    if not m:
        return None
    token = m.group(0).lower()
    if any(k in token for k in ("vs", "versus", "alternative")):
        angle = "Comparison Matrix & Proof vs Alternatives"
        base_score = 72
    elif any(k in token for k in ("fake", "real", "original", "worth it")):
        angle = "Authenticity Verification, Material Specs & Risk Reversal"
        base_score = 76
    elif any(k in token for k in ("review",)):
        angle = "Verified Customer Proof & Uncut Review Compilation"
        base_score = 70
    elif any(k in token for k in ("problem", "does it", "safe", "tarnish", "care", "return", "warranty")):
        angle = "Objection Buster Demo, Care Guide & Return Guarantee"
        base_score = 74
    else:
        angle = "Educational Proof & Side-by-Side Demo"
        base_score = 65

    score = min(100, int(round(base_score + min(15, spend / 50.0) + min(10, impressions / 200.0) + (5 if conversions == 0 and spend > 0 else 0))))
    return {
        "query": _clean_text(query),
        "trigger": token,
        "spend": round(spend, 2),
        "impressions": int(round(impressions)),
        "conversions": round(conversions, 2),
        "opportunity_score": score,
        "creative_angle": angle,
    }


def get_keywords_state(root: Path) -> dict[str, Any]:
    """Return search terms, keywords, 4-tier classification, objection queries, negatives, and blueprint."""
    root = Path(root)
    ctx = _load_brand_context(root)
    brand_tokens = ctx.get("brand_tokens") or []
    competitors = ctx.get("competitors") or []

    product_tokens: set[str] = set()
    for p in ctx.get("catalog") or []:
        for tok in re.findall(r"[a-z0-9]{3,}", f"{p.get('name', '')} {p.get('what_it_is', '')} {p.get('key_features', '')}".lower()):
            if tok not in _BRAND_STOPWORDS:
                product_tokens.add(tok)

    raw_st = _read_csv_dicts(_inputs_dir(root) / "search_terms.csv")
    raw_kw = _read_csv_dicts(_inputs_dir(root) / "keywords.csv")

    tiers = ("tier1_transactional", "tier2_comparison", "tier3_problem_aware", "tier4_competitor", "brand_defense", "irrelevant_waste")
    tier_counts = {t: 0 for t in tiers}
    tier_spend = {t: 0.0 for t in tiers}
    tier_conversions = {t: 0.0 for t in tiers}

    search_terms: list[dict[str, Any]] = []
    objection_queries: list[dict[str, Any]] = []
    neg_candidates_map: dict[tuple[str, str], dict[str, Any]] = {}

    for r in raw_st:
        term = str(r.get("search_term") or "").strip()
        if not term:
            continue
        impr = int(round(_parse_num(r.get("impressions"))))
        clicks = int(round(_parse_num(r.get("clicks"))))
        spend = round(_parse_num(r.get("spend") if "spend" in r else r.get("cost")), 2)
        conv = round(_parse_num(r.get("conversions")), 2)
        conv_val = round(_parse_num(r.get("conversion_value")), 2)
        ctr = round(_parse_num(r.get("ctr")), 2) if r.get("ctr") else (round(clicks * 100.0 / impr, 2) if impr > 0 else 0.0)

        tier, tier_reason = _classify_intent_tier(
            term,
            brand_tokens=brand_tokens,
            competitors=competitors,
            product_tokens=product_tokens,
            spend=spend,
            conversions=conv,
            clicks=clicks,
        )
        tier_counts[tier] += 1
        tier_spend[tier] = round(tier_spend[tier] + spend, 2)
        tier_conversions[tier] = round(tier_conversions[tier] + conv, 2)

        obj = _detect_objection(term, spend, impr, conv)
        if obj:
            obj["tier"] = tier
            objection_queries.append(obj)

        # Smart negative candidate extraction
        waste_hit = _matches_waste(term.lower())
        if waste_hit:
            key = (waste_hit, "phrase")
            cur = neg_candidates_map.setdefault(key, {
                "term": waste_hit,
                "match_type": "phrase",
                "campaign_scope": "All Non-Brand Search & Shopping",
                "wasted_spend": 0.0,
                "clicks": 0,
                "reason": f"Ecommerce waste modifier '{waste_hit}' detected in search terms",
                "source": "search_term_waste",
            })
            cur["wasted_spend"] = round(cur["wasted_spend"] + spend, 2)
            cur["clicks"] += clicks
        elif tier == "irrelevant_waste" or (spend > 0 and conv == 0 and (spend >= 100 or clicks >= 3)):
            key = (term.lower(), "exact")
            cur = neg_candidates_map.setdefault(key, {
                "term": term,
                "match_type": "exact",
                "campaign_scope": str(r.get("campaign") or "Non-Brand Search"),
                "wasted_spend": 0.0,
                "clicks": 0,
                "reason": f"Zero conversions on {spend:.2f} spend ({clicks} clicks)",
                "source": "zero_conversion_spend",
            })
            cur["wasted_spend"] = round(cur["wasted_spend"] + spend, 2)
            cur["clicks"] += clicks

        search_terms.append({
            "search_term": term,
            "match_type": str(r.get("match_type") or "broad"),
            "campaign": str(r.get("campaign") or ""),
            "ad_group": str(r.get("ad_group") or ""),
            "impressions": impr,
            "clicks": clicks,
            "ctr": ctr,
            "spend": spend,
            "conversions": conv,
            "conversion_value": conv_val,
            "roas": _round_opt(_div(conv_val, spend), 2),
            "intent_tier": tier,
            "tier_reason": tier_reason,
            "is_objection": bool(obj),
        })

    keywords: list[dict[str, Any]] = []
    for r in raw_kw:
        kw = str(r.get("keyword") or "").strip()
        if not kw:
            continue
        spend = round(_parse_num(r.get("spend") if "spend" in r else r.get("cost")), 2)
        conv = round(_parse_num(r.get("conversions")), 2)
        clicks = int(round(_parse_num(r.get("clicks"))))
        impr = int(round(_parse_num(r.get("impressions"))))
        conv_val = round(_parse_num(r.get("conversion_value")), 2)
        tier, tier_reason = _classify_intent_tier(
            kw,
            brand_tokens=brand_tokens,
            competitors=competitors,
            product_tokens=product_tokens,
            spend=spend,
            conversions=conv,
            clicks=clicks,
        )
        keywords.append({
            "keyword": kw,
            "match_type": str(r.get("match_type") or "phrase"),
            "campaign": str(r.get("campaign") or ""),
            "ad_group": str(r.get("ad_group") or ""),
            "status": str(r.get("status") or "enabled"),
            "quality_score": _parse_opt_int(r.get("quality_score")),
            "max_cpc": round(_parse_num(r.get("max_cpc")), 2),
            "impressions": impr,
            "clicks": clicks,
            "spend": spend,
            "conversions": conv,
            "conversion_value": conv_val,
            "roas": _round_opt(_div(conv_val, spend), 2),
            "intent_tier": tier,
            "tier_reason": tier_reason,
        })

    # Add Brand Defense PMax exclusion recommendations
    bname = ctx.get("brand_name") or root.name
    if bname:
        key_b = (bname.lower(), "phrase")
        neg_candidates_map.setdefault(key_b, {
            "term": bname,
            "match_type": "phrase",
            "campaign_scope": "PMax & Non-Brand Search",
            "wasted_spend": 0.0,
            "clicks": 0,
            "reason": "Brand defense exclusion to stop PMax and non-brand search from cannibalizing branded queries",
            "source": "pmax_brand_exclusion",
        })

    saved_negatives = _load_saved_negatives(root)
    saved_keys = {(str(x.get("term") or "").lower(), str(x.get("match_type") or "phrase").lower()) for x in saved_negatives}
    negative_candidates = [
        {**c, "already_saved": (c["term"].lower(), c["match_type"].lower()) in saved_keys}
        for c in sorted(neg_candidates_map.values(), key=lambda x: (-x["wasted_spend"], x["term"]))
    ]

    objection_queries.sort(key=lambda x: (-x["opportunity_score"], -x["spend"]))
    search_terms.sort(key=lambda x: (-x["spend"], -x["impressions"]))
    keywords.sort(key=lambda x: (-x["spend"], -x["clicks"]))

    blueprint = _read_json(_desk_dir(root) / "keyword_blueprint.json", None)
    handoffs_data = _read_json(_desk_dir(root) / "creative_handoff.json", {})
    handoffs = handoffs_data.get("handoffs") if isinstance(handoffs_data, dict) else []

    return _clean_obj({
        "has_search_terms": len(search_terms) > 0,
        "has_keywords": len(keywords) > 0,
        "brand_name": bname,
        "tier_counts": tier_counts,
        "tier_spend": tier_spend,
        "tier_conversions": tier_conversions,
        "search_terms": search_terms,
        "keywords": keywords,
        "objection_queries": objection_queries,
        "negative_candidates": negative_candidates,
        "saved_negatives": saved_negatives,
        "blueprint": blueprint,
        "creative_handoffs": handoffs or [],
    })


def generate_keyword_blueprint(root: Path, product: str | None = None, focus: str = "") -> dict[str, Any]:
    """Generate a Brand-Brain-grounded 4-tier keyword + brand defense + starter negative blueprint (works offline)."""
    root = Path(root)
    ctx = _load_brand_context(root)
    bname = ctx.get("brand_name") or root.name
    catalog = ctx.get("catalog") or []

    picked = None
    if product:
        p_low = product.strip().lower()
        picked = next((p for p in catalog if p_low in p["name"].lower() or p["name"].lower() in p_low), None)
    if not picked and catalog:
        picked = catalog[0]
    prod_name = _clean_text(product or (picked["name"] if picked else ctx.get("hero_product") or bname))
    prod_features = _clean_text((picked or {}).get("key_features") or (ctx.get("usps") or [""])[0])
    cat_label = _clean_text(ctx.get("category") or "ecommerce")
    focus_clean = _clean_text(focus)

    # Extract concise feature phrase (2-4 words) for query realism
    feat_words = [w for w in re.findall(r"[a-zA-Z0-9]+", prod_features) if w.lower() not in _BRAND_STOPWORDS]
    feat_short = " ".join(feat_words[:2]) if feat_words else ""

    def _kw_entry(kw: str, match_type: str, intent_note: str) -> dict[str, str]:
        return {
            "keyword": _clean_text(kw).lower(),
            "match_type": match_type,
            "intent_note": _clean_text(intent_note),
        }

    t1 = [
        _kw_entry(f"buy {prod_name}", "exact", "Direct purchase intent -> exact PDP"),
        _kw_entry(f"{prod_name} online", "phrase", "Online shopping intent -> exact PDP"),
        _kw_entry(f"{prod_name} price", "phrase", "Commercial price check -> PDP with clear pricing"),
        _kw_entry(f"shop {prod_name}", "phrase", "Commercial action modifier"),
    ]
    if feat_short:
        t1.append(_kw_entry(f"{feat_short} {prod_name}", "phrase", "Attribute-qualified transactional search"))
    if focus_clean:
        t1.append(_kw_entry(f"{prod_name} {focus_clean}", "phrase", f"Focused campaign modifier: {focus_clean}"))

    t2 = [
        _kw_entry(f"best {prod_name}", "phrase", "Evaluation stage -> comparison LP / social proof"),
        _kw_entry(f"{prod_name} reviews", "phrase", "Trust validation -> verified reviews & rating snippets"),
        _kw_entry(f"{bname} {prod_name} review", "phrase", "Brand-specific evaluation -> authenticity & proof"),
        _kw_entry(f"{prod_name} alternatives", "phrase", "Category comparison -> US vs Them differentiator"),
        _kw_entry(f"is {bname} worth it", "phrase", "High-intent objection -> guarantee & proof angle"),
    ]

    pains = ctx.get("pains") or []
    pain_phrase = ""
    if pains:
        pw = [w for w in re.findall(r"[a-zA-Z0-9]+", pains[0]) if w.lower() not in _BRAND_STOPWORDS]
        pain_phrase = " ".join(pw[:3])
    t3 = [
        _kw_entry(f"best {cat_label} gift", "phrase", "Gifting & occasion problem-aware traffic"),
        _kw_entry(f"how to choose {prod_name}", "phrase", "Research-stage guide -> education advertorial"),
        _kw_entry(f"safe {prod_name} for daily use", "phrase", "Safety & durability concern -> spec proof"),
    ]
    if pain_phrase:
        t3.append(_kw_entry(f"solution for {pain_phrase}", "phrase", f"Avatar pain point: {pains[0][:60]}"))
    if ctx.get("avatar_names"):
        t3.append(_kw_entry(f"{prod_name} for {ctx['avatar_names'][0]}", "phrase", f"Persona-aligned query ({ctx['avatar_names'][0]})"))

    competitors = ctx.get("competitors") or []
    t4: list[dict[str, str]] = []
    for comp in competitors[:3]:
        t4.append(_kw_entry(f"{comp} alternative", "exact", f"Budget-capped competitor conquesting vs {comp}"))
        t4.append(_kw_entry(f"{bname} vs {comp}", "phrase", f"Direct head-to-head comparison vs {comp}"))
    if not t4:
        t4.append(_kw_entry(f"{cat_label} brand alternatives", "phrase", "Category rival conquesting (cap budget at 10%)"))

    brand_def = [
        _kw_entry(bname, "exact", "Core brand defense (isolate from PMax & Non-Brand)"),
        _kw_entry(f"{bname} official", "exact", "Navigational brand defense"),
        _kw_entry(f"{bname} {prod_name}", "phrase", "Branded product search"),
    ]
    if ctx.get("store_url"):
        dom = re.sub(r"^https?://", "", ctx["store_url"]).split("/")[0]
        if dom:
            brand_def.append(_kw_entry(dom, "exact", "Domain query protection"))

    starter_negatives = [
        {"term": "free", "match_type": "phrase", "campaign_scope": "Non-Brand Search & Shopping", "reason": "Eliminates zero-intent freebie seekers"},
        {"term": "diy", "match_type": "phrase", "campaign_scope": "Non-Brand Search & Shopping", "reason": "Excludes homemade / do-it-yourself tutorials"},
        {"term": "wholesale", "match_type": "phrase", "campaign_scope": "Non-Brand Search & Shopping", "reason": "Filters B2B bulk sourcing queries"},
        {"term": "cheap", "match_type": "phrase", "campaign_scope": "Non-Brand Search & Shopping", "reason": "Protects margin from lowest-price bargain hunters"},
        {"term": "repair", "match_type": "phrase", "campaign_scope": "All Non-Brand Search", "reason": "Excludes after-market repair intent"},
        {"term": "second hand", "match_type": "phrase", "campaign_scope": "Non-Brand Search & Shopping", "reason": "Excludes used/resale queries"},
        {"term": "jobs", "match_type": "phrase", "campaign_scope": "Account-Wide", "reason": "Blocks employment and salary searches"},
        {"term": "pdf", "match_type": "phrase", "campaign_scope": "Account-Wide", "reason": "Blocks document / manual downloads"},
        {"term": bname.lower(), "match_type": "phrase", "campaign_scope": "PMax & Non-Brand Search", "reason": "Prevents PMax and Non-Brand Search from cannibalizing Brand queries"},
    ]

    groups = {
        "tier1_transactional": {"label": "Tier 1: Transactional (Exact PDP)", "keywords": t1},
        "tier2_comparison": {"label": "Tier 2: Comparison & Evaluation", "keywords": t2},
        "tier3_problem_aware": {"label": "Tier 3: Problem-Aware & Gifting", "keywords": t3},
        "tier4_competitor": {"label": "Tier 4: Competitor (Budget-Capped)", "keywords": t4},
        "brand_defense": {"label": "Brand Defense (Isolated)", "keywords": brand_def},
    }
    total_kws = sum(len(g["keywords"]) for g in groups.values())

    blueprint = _clean_obj({
        "ok": True,
        "source": "brand_brain_blueprint",
        "brand_name": bname,
        "product": prod_name,
        "focus": focus_clean,
        "generated_at": _now_iso(),
        "total_keywords": total_kws,
        "groups": groups,
        "tiers": {k: v["keywords"] for k, v in groups.items()},
        "starter_negatives": starter_negatives,
        "structure_note": "Keep Brand Defense in an isolated exact campaign and apply brand negatives to PMax and Non-Brand Search.",
    })

    _write_json_atomic(_desk_dir(root) / "keyword_blueprint.json", blueprint)

    # Emit closed-loop bus event
    try:
        ev_fn = getattr(coherence, "append_loop_event", None) or getattr(coherence, "record_cross_desk_event", None)
        if ev_fn is not None:
            ev_fn(
                root,
                "google_keyword_blueprint",
                source_desk="google_ads",
                target_desk="creative_desk",
                summary=f"Generated 4-tier Google keyword blueprint for {prod_name} ({total_kws} keywords, {len(starter_negatives)} starter negatives)",
                details={"product": prod_name, "total_keywords": total_kws},
            )
    except Exception:
        pass

    return blueprint


def save_negative_keywords(root: Path, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Normalize, deduplicate, and persist negative keywords to outputs/google_ads_desk/negative_keywords.json."""
    root = Path(root)
    if not isinstance(items, list):
        raise ValueError("items must be a list of negative keyword objects")

    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in items:
        if isinstance(raw, str):
            raw_obj: dict[str, Any] = {"term": raw}
        elif isinstance(raw, dict):
            raw_obj = raw
        else:
            continue

        term_raw = str(raw_obj.get("term") or raw_obj.get("keyword") or "").strip()
        if not term_raw:
            continue

        inferred_match = str(raw_obj.get("match_type") or "").strip().lower()
        term = term_raw
        if term.startswith("[") and term.endswith("]") and len(term) > 2:
            term = term[1:-1].strip()
            inferred_match = inferred_match or "exact"
        elif term.startswith('"') and term.endswith('"') and len(term) > 2:
            term = term[1:-1].strip()
            inferred_match = inferred_match or "phrase"
        match_type = inferred_match or "phrase"
        if match_type not in NEGATIVE_MATCH_TYPES:
            raise ValueError(f"Unsupported match_type {match_type!r}; expected exact, phrase, or broad")

        scope = _clean_text(raw_obj.get("campaign_scope") or raw_obj.get("campaign") or "Account-Wide") or "Account-Wide"
        reason = _clean_text(raw_obj.get("reason") or "Excluded negative keyword")
        approved = bool(raw_obj.get("approved", True))

        dedup_key = (term.lower(), match_type, scope.lower())
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        normalized.append({
            "term": _clean_text(term),
            "match_type": match_type,
            "campaign_scope": scope,
            "reason": reason,
            "approved": approved,
        })

    payload = _clean_obj({
        "updated_at": _now_iso(),
        "count": len(normalized),
        "approved_count": sum(1 for x in normalized if x["approved"]),
        "items": normalized,
    })
    _write_json_atomic(_desk_dir(root) / "negative_keywords.json", payload)
    return {"ok": True, **payload}


def export_negatives_csv(root: Path) -> tuple[bytes, str, str]:
    """Export saved negatives as Google Ads Editor CSV bytes."""
    root = Path(root)
    items = _load_saved_negatives(root)
    approved = [x for x in items if x.get("approved", True)]
    export_rows = approved if approved else items
    if not export_rows:
        bp = _read_json(_desk_dir(root) / "keyword_blueprint.json", {})
        export_rows = (bp.get("starter_negatives") or []) if isinstance(bp, dict) else []

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["Campaign", "Ad Group", "Keyword", "Criterion Type"])
    crit_map = {"exact": "Negative Exact", "phrase": "Negative Phrase", "broad": "Negative Broad"}
    for it in export_rows:
        mt = str(it.get("match_type") or "phrase").lower()
        w.writerow([
            _clean_text(it.get("campaign_scope") or "All Campaigns"),
            "",
            _clean_text(it.get("term") or ""),
            crit_map.get(mt, "Negative Phrase"),
        ])
    csv_bytes = _clean_text(buf.getvalue()).encode("utf-8")
    return csv_bytes, "text/csv; charset=utf-8", "google_negative_keywords.csv"


def send_objection_to_creative(
    root: Path,
    query: str,
    tier: str = "tier2_comparison",
    product: str | None = None,
) -> dict[str, Any]:
    """Queue an objection / search query angle for Creative Desk (#creative-google & #creative-static)."""
    root = Path(root)
    clean_q = _clean_text(query)
    if not clean_q:
        raise ValueError("query is required")

    ctx = _load_brand_context(root)
    prod_name = _clean_text(product or ctx.get("hero_product") or ctx.get("brand_name") or "Featured Product")
    obj_info = _detect_objection(clean_q, 0.0, 0.0, 0.0)
    angle = obj_info["creative_angle"] if obj_info else "High-Intent Search Objection & Proof Angle"

    hid = "gh_" + hashlib.sha1(f"{clean_q.lower()}|{prod_name.lower()}".encode("utf-8")).hexdigest()[:10]
    handoff = _clean_obj({
        "id": hid,
        "source": "google_ads_search_terms",
        "query": clean_q,
        "tier": _clean_text(tier or "tier2_comparison"),
        "product": prod_name,
        "title": f"Search Objection Ad: {clean_q}",
        "hook": f"Searching '{clean_q}'? Here is what verified {prod_name} buyers experience.",
        "angle": angle,
        "target_desks": ["creative-google", "creative-static"],
        "created_at": _now_iso(),
    })

    hpath = _desk_dir(root) / "creative_handoff.json"
    existing = _read_json(hpath, {})
    cur_list = list(existing.get("handoffs") or []) if isinstance(existing, dict) else []
    cur_list = [h for h in cur_list if h.get("id") != hid]
    cur_list.insert(0, handoff)
    _write_json_atomic(hpath, {"updated_at": _now_iso(), "handoffs": cur_list[:50]})

    try:
        ev_fn = getattr(coherence, "append_loop_event", None) or getattr(coherence, "record_cross_desk_event", None)
        if ev_fn is not None:
            ev_fn(
                root,
                "google_objection_to_creative",
                source_desk="google_ads",
                target_desk="creative_desk",
                summary=f"Sent Google objection '{clean_q}' ({tier}) to Creative Desk for {prod_name}",
                details={"handoff_id": hid, "query": clean_q, "tier": tier, "product": prod_name},
            )
    except Exception:
        pass

    return _clean_obj({
        "ok": True,
        "handoff": handoff,
        "handoffs_count": len(cur_list),
        "redirect_hash": "#creative-google",
    })


# ------------------------------------------------------------------ 6. Audit: Bidding Guardrails, 5-Gate Checklist, Headlines & Feed Titles

def _load_catalog_for_titles(root: Path) -> list[dict[str, str]]:
    """Load catalog items preferring inputs/google_ads/feed.csv then Brand Brain catalog."""
    root = Path(root)
    feed_rows = _read_csv_dicts(_inputs_dir(root) / "feed.csv")
    ctx = _load_brand_context(root)
    bname = ctx.get("brand_name") or root.name

    items: list[dict[str, str]] = []
    seen_titles: set[str] = set()
    if feed_rows:
        for r in feed_rows:
            title = _clean_text(r.get("title") or "")
            if not title:
                continue
            seen_titles.add(title.lower())
            items.append({
                "id": _clean_text(r.get("id") or ""),
                "title": title,
                "price": _clean_text(r.get("price") or ""),
                "availability": _clean_text(r.get("availability") or "in_stock"),
                "condition": _clean_text(r.get("condition") or "new"),
                "gtin": _clean_text(r.get("gtin") or ""),
                "brand": _clean_text(r.get("brand") or bname),
                "product_type": _clean_text(r.get("product_type") or ""),
                "status": _clean_text(r.get("status") or "active"),
                "source": "feed_csv",
            })

    for p in ctx.get("catalog") or []:
        name = _clean_text(p.get("name") or "")
        if not name or name.lower() in seen_titles:
            continue
        seen_titles.add(name.lower())
        items.append({
            "id": "bb_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8],
            "title": name,
            "price": _clean_text(p.get("price") or ""),
            "availability": "in_stock",
            "condition": "new",
            "gtin": "",
            "brand": bname,
            "product_type": _clean_text(ctx.get("category") or ""),
            "what_it_is": _clean_text(p.get("what_it_is") or ""),
            "key_features": _clean_text(p.get("key_features") or ""),
            "core_benefit": _clean_text(p.get("core_benefit") or ""),
            "status": "catalog_only",
            "source": "brand_brain",
        })
    return items


def get_audit_state(root: Path) -> dict[str, Any]:
    """Return RSA assets summary, saved headline/title audits, margin-backed tROAS guardrails, and 5-Gate Scaling Checklist."""
    root = Path(root)
    conn = get_connection_status(root)
    ctx_bb = _load_brand_context(root)
    store_ctx, frm_used, to_used = _load_store_context(root, None, None)

    ads_rows = _read_csv_dicts(_inputs_dir(root) / "ads_assets.csv")
    hl_total = 0
    desc_total = 0
    strength_counts: dict[str, int] = defaultdict(int)
    for r in ads_rows:
        hls = [x.strip() for x in str(r.get("headlines") or "").split("|") if x.strip()]
        descs = [x.strip() for x in str(r.get("descriptions") or "").split("|") if x.strip()]
        hl_total += len(hls)
        desc_total += len(descs)
        st = str(r.get("ad_strength") or "Unknown").strip() or "Unknown"
        strength_counts[st] += 1

    ads_assets_summary = {
        "rows": len(ads_rows),
        "headlines_count": hl_total,
        "descriptions_count": desc_total,
        "ad_strength": dict(strength_counts),
    }

    headline_audit = _read_json(_desk_dir(root) / "headline_audit.json", None)
    title_opts = _read_json(_desk_dir(root) / "title_optimizations.json", None)
    catalog_items = _load_catalog_for_titles(root)
    feed_rows = _read_csv_dicts(_inputs_dir(root) / "feed.csv")

    # Google campaign conversions & actual ROAS (if connected)
    camp_rows, _ = _load_google_campaign_rows(root, frm_used, to_used, ctx_bb.get("brand_tokens") or []) if conn["has_google_ads"] else ([], False)
    tot_spend = sum(float(r["spend"] or 0.0) for r in camp_rows)
    tot_conv = sum(float(r["conversions"] or 0.0) for r in camp_rows)
    tot_val = sum(float(r["conversion_value"] or 0.0) for r in camp_rows)
    actual_roas = _round_opt(_div(tot_val, tot_spend), 2) if camp_rows and tot_spend > 0 else None
    days_span = max(1, (date.fromisoformat(to_used) - date.fromisoformat(frm_used)).days + 1)
    monthly_conversions = _round_opt(tot_conv * (30.0 / days_span), 1) if camp_rows else None

    # Margin-Backed Bidding & tROAS Guardrails
    gm_ratio = store_ctx.get("gross_margin_ratio")
    breakeven_roas = round(1.0 / float(gm_ratio), 2) if gm_ratio and float(gm_ratio) > 0 else None
    if breakeven_roas is not None:
        cold_start_troas = round(breakeven_roas * 1.15, 2)
        if actual_roas is not None and actual_roas > breakeven_roas:
            # Set cold/scaling target 10-15% below actual to avoid starving bidding volume
            recommended_troas = round(max(breakeven_roas * 1.05, actual_roas * 0.88), 2)
            troas_rationale = (
                f"Actual Google ROAS ({actual_roas}x) exceeds break-even ({breakeven_roas}x). "
                f"Set tROAS at {recommended_troas}x (12% below actual, safely above break-even) to avoid signal starvation."
            )
        else:
            recommended_troas = cold_start_troas
            troas_rationale = (
                f"Break-even ROAS is {breakeven_roas}x ({round(float(gm_ratio) * 100.0, 1)}% gross margin). "
                f"Cold-start tROAS floor is {cold_start_troas}x (15% cushion above break-even) once >= 15 monthly conversions exist; use Maximize Conversions without tROAS before that."
            )
        aov = store_ctx.get("store_aov")
        max_cpc_cap = round(float(aov) * float(gm_ratio) * 0.02, 2) if aov else None
        max_cpc_guidance = (
            f"Portfolio Max CPC cap around {max_cpc_cap} (assuming 2% CVR at gross margin contribution) prevents click inflation on broad search."
            if max_cpc_cap is not None
            else "Use Portfolio Max CPC cap = (AOV x Gross Margin % x Expected CVR) to protect non-brand CPCs."
        )
    else:
        cold_start_troas = None
        recommended_troas = None
        troas_rationale = "Connect Store orders and COGS to derive break-even ROAS and margin-backed tROAS guardrails."
        max_cpc_cap = None
        max_cpc_guidance = "Add product costs / store AOV to calculate portfolio Max CPC caps."

    drift_risk = bool(camp_rows and ((monthly_conversions or 0) < 30 or (recommended_troas and actual_roas and recommended_troas > actual_roas * 1.15)))
    aug_2026_warning = {
        "active": drift_risk,
        "title": "August 2026 Budget-Limited tROAS Drift Guardrail",
        "detail": (
            "Under Google Ads' August 2026 budget-limited bidding updates, tROAS campaigns constrained by daily budget can spike CPCs into short bursts or stall delivery. "
            "Ensure daily budget is >= 2x target CPA / avg conversion value and keep tROAS 10-15% below trailing actual ROAS."
        ),
    }

    bidding_guardrails = {
        "gross_margin_ratio": gm_ratio,
        "gross_margin_pct": round(float(gm_ratio) * 100.0, 2) if gm_ratio is not None else None,
        "gross_margin_source": store_ctx.get("gross_margin_source"),
        "breakeven_roas": breakeven_roas,
        "cold_start_target_roas": cold_start_troas,
        "recommended_target_roas": recommended_troas,
        "actual_roas": actual_roas,
        "monthly_conversions": monthly_conversions,
        "max_cpc_cap_estimate": max_cpc_cap,
        "max_cpc_cap_guidance": max_cpc_guidance,
        "rationale": troas_rationale,
        "aug_2026_troas_drift_warning": aug_2026_warning,
    }

    # 5-Gate Retail Scaling Readiness Checklist
    # Gate 1: Feed Health
    feed_issues = [
        r for r in feed_rows
        if any(w in str(r.get("status") or "").lower() for w in ("disapprov", "error", "warning", "missing"))
        or not str(r.get("price") or "").strip()
    ]
    if feed_rows and not feed_issues:
        g1_status, g1_detail = "pass", f"Merchant feed imported ({len(feed_rows)} SKUs) with clean status and pricing."
    elif feed_rows:
        g1_status, g1_detail = "warn", f"Merchant feed imported ({len(feed_rows)} SKUs), {len(feed_issues)} SKU(s) have price/status warnings."
    elif title_opts and title_opts.get("count", 0) > 0:
        g1_status, g1_detail = "warn", f"Brand Brain catalog title optimization ready ({title_opts['count']} SKUs); import Merchant Feed CSV to verify live GTIN/status."
    else:
        g1_status, g1_detail = "fail", "No Merchant Feed CSV imported yet. Import feed.csv or run Product Title Optimizer."

    # Gate 2: Conversion Tracking / GA4 & Enhanced Conversions
    ga4_purchases = ((conn.get("ga4_summary") or {}).get("site_baseline") or {}).get("purchases") or 0
    has_g_conv_val = any(float(r.get("conversion_value") or 0.0) > 0 for r in camp_rows)
    if has_g_conv_val and conn["has_ga4"]:
        g2_status, g2_detail = "pass", "Google Ads conversion values and GA4 ecommerce tracking are both verified."
    elif has_g_conv_val or (conn["has_ga4"] and ga4_purchases > 0):
        g2_status, g2_detail = "warn", "Partial conversion telemetry (GA4 or Google Ads values present); verify Enhanced Conversions parity before aggressive tROAS scaling."
    else:
        g2_status, g2_detail = "fail", "No verified GA4 purchases or Google Ads conversion values detected yet."

    # Gate 3: Brand vs Non-Brand Separation
    saved_negs = _load_saved_negatives(root)
    brand_tokens = ctx_bb.get("brand_tokens") or []
    has_brand_neg = any(
        n.get("approved", True)
        and (
            "brand" in str(n.get("reason") or "").lower()
            or "pmax" in str(n.get("campaign_scope") or "").lower()
            or any(bt in str(n.get("term") or "").lower() for bt in brand_tokens)
        )
        for n in saved_negs
    )
    brand_conv = sum(float(r["conversions"] or 0.0) for r in camp_rows if r["campaign_type"] == "search_brand")
    brand_conv_share = (brand_conv * 100.0 / tot_conv) if tot_conv > 0 else 0.0
    if has_brand_neg and (not camp_rows or brand_conv_share <= 35.0):
        g3_status, g3_detail = "pass", f"Brand exclusions saved ({len(saved_negs)} negatives) and brand conversion share is controlled."
    elif has_brand_neg or saved_negs:
        g3_status, g3_detail = "warn", f"Saved {len(saved_negs)} negatives, but brand conversion share is {brand_conv_share:.1f}% (watch PMax/Non-Brand overlap)."
    else:
        g3_status, g3_detail = "fail", "No Brand Exclusion negatives saved yet. Isolate Brand Search and add Brand negatives to PMax."

    # Gate 4: Creative Velocity
    gcopy = _read_json(root / "outputs" / "creative_desk" / "google_copy.json", {})
    gcopy_cnt = len(gcopy.get("packs") or gcopy.get("items") or []) if isinstance(gcopy, dict) else 0
    st_studio = _read_json(root / "outputs" / "creative_desk" / "static_studio.json", {})
    static_cnt = len(st_studio.get("items") or []) if isinstance(st_studio, dict) else 0
    vid_dir = root / "outputs" / "creative_desk" / "video"
    vid_cnt = len(list(vid_dir.glob("*.json"))) if vid_dir.is_dir() else 0
    aud_score = (headline_audit or {}).get("score") or 0
    if (gcopy_cnt >= 1 or hl_total >= 10) and (static_cnt + vid_cnt >= 3 or aud_score >= 70):
        g4_status, g4_detail = "pass", f"Creative velocity ready ({hl_total} imported headlines, {gcopy_cnt} Google copy packs, {static_cnt} static, {vid_cnt} video)."
    elif hl_total > 0 or gcopy_cnt > 0 or static_cnt > 0 or vid_cnt > 0 or headline_audit is not None:
        g4_status, g4_detail = "warn", f"Partial creative coverage ({hl_total} headlines, {gcopy_cnt} Google packs, {static_cnt + vid_cnt} visual assets). Expand RSA + Demand Gen variants."
    else:
        g4_status, g4_detail = "fail", "No RSA headlines audited or Creative Desk assets built yet."

    # Gate 5: Bid Strategy Maturity
    if monthly_conversions is not None and monthly_conversions >= 50:
        g5_status, g5_detail = "pass", f"{monthly_conversions} monthly conversions supports mature tROAS / tCPA bidding."
    elif (monthly_conversions is not None and monthly_conversions >= 15) or breakeven_roas is not None:
        g5_status, g5_detail = "warn", (
            f"Monthly conversions ({monthly_conversions or 0}) below 50; use margin-backed floor ({breakeven_roas}x b/e) with conservative tROAS."
            if breakeven_roas is not None
            else f"Monthly conversions ({monthly_conversions}) below 50; build signal volume before tightening tROAS."
        )
    else:
        g5_status, g5_detail = "fail", "Under 15 monthly conversions and no margin floor verified yet; start with Max Clicks / Max Conversions."

    scaling_gates = [
        {"gate": 1, "id": "feed_health", "title": "Feed Health", "status": g1_status, "passed": g1_status == "pass", "detail": g1_detail, "action_hint": "Import Merchant Feed CSV or run Title Optimizer"},
        {"gate": 2, "id": "conversion_tracking", "title": "Conversion Tracking & GA4 Parity", "status": g2_status, "passed": g2_status == "pass", "detail": g2_detail, "action_hint": "Verify GA4 + Enhanced Conversions"},
        {"gate": 3, "id": "brand_nonbrand_separation", "title": "Brand vs Non-Brand Separation", "status": g3_status, "passed": g3_status == "pass", "detail": g3_detail, "action_hint": "Save Brand Exclusion negatives on Keywords tab"},
        {"gate": 4, "id": "creative_velocity", "title": "Creative Velocity", "status": g4_status, "passed": g4_status == "pass", "detail": g4_detail, "action_hint": "Audit headlines & generate RSA/Demand Gen assets"},
        {"gate": 5, "id": "bid_strategy_maturity", "title": "Bid Strategy Maturity", "status": g5_status, "passed": g5_status == "pass", "detail": g5_detail, "action_hint": "Verify 50+ conversions/mo or margin-backed tROAS floor"},
    ]

    return _clean_obj({
        "status": conn["status"],
        "has_google_ads": conn["has_google_ads"],
        "has_feed": conn["has_feed"],
        "has_ads_assets": conn["has_ads_assets"],
        "feed_count": len(feed_rows),
        "catalog_count": len(catalog_items),
        "catalog_items": catalog_items,
        "ads_assets_summary": ads_assets_summary,
        "headline_audit": headline_audit,
        "title_optimizations": title_opts,
        "bidding_guardrails": bidding_guardrails,
        "scaling_gates": scaling_gates,
        "ready_gates_count": sum(1 for g in scaling_gates if g["passed"]),
        "total_gates": 5,
    })


def _classify_copy_angles(text: str, brand_tokens: list[str], kw_tokens: set[str]) -> list[str]:
    low = str(text or "").lower()
    angles: list[str] = []
    if brand_tokens and any(re.search(rf"\b{re.escape(bt)}\b", low) for bt in brand_tokens if len(bt) >= 3):
        angles.append("brand")
    if re.search(r"\b(?:reviews?|rated|stars?|trusted|customers?|happy|verified|bestsell\w*|loved|\d+\+?\s*(?:orders|buyers|reviews))\b", low):
        angles.append("social_proof")
    if re.search(
        r"(?:(?:₹|\$|€|£)\s*\d|\brs\.?\s*\d|\d+\s*%\s*off|\b(?:off|save|free\s+shipping|cod|bundle|kit|under\s+(?:₹|\$|rs\.?)?\s*\d|discount|deal|offer)\b)",
        low,
    ):
        angles.append("offer")
    if re.search(r"\b(?:shop|buy|order|discover|explore|get|today|now|limited)\b", low):
        angles.append("urgency_cta")
    if re.search(r"\b(?:gold|silver|steel|cotton|silicone|925|18k|14k|22k|waterproof|leakproof|ml|gram|grade|tested|certified|bpa[- ]?free|anti[- ]?tarnish|stainless|brass|ceramic)\b", low):
        angles.append("material_spec")
    if re.search(r"\b(?:comfort|durable|lasting|fast|easy|safe|protect|glow|pure|daily|everyday|spill[- ]?free|lightweight|skin|style|upgrade|keeps|cold|warm|strong)\b", low):
        angles.append("benefit")
    toks = set(re.findall(r"[a-z0-9]{3,}", low))
    if kw_tokens and (toks & kw_tokens):
        angles.append("keyword_match")
    return angles


def analyze_past_headlines(
    root: Path,
    headlines: list[str] | None = None,
    descriptions: list[str] | None = None,
    bidding_keywords: list[str] | None = None,
) -> dict[str, Any]:
    """Audit RSA/PMax headlines (<=30 chars) & descriptions (<=90 chars) for length, angles, overlap, and keyword fit."""
    root = Path(root)
    ctx = _load_brand_context(root)
    brand_tokens = ctx.get("brand_tokens") or []

    def _coerce_lines(val: Any) -> list[str]:
        if val is None:
            return []
        if isinstance(val, str):
            parts = re.split(r"\n|\|", val)
            return [_clean_text(p) for p in parts if _clean_text(p)]
        if isinstance(val, list):
            out: list[str] = []
            for x in val:
                s = _clean_text(x)
                if s and s not in out:
                    out.append(s)
            return out
        return []

    hl_list = _coerce_lines(headlines)
    desc_list = _coerce_lines(descriptions)
    source = "manual_input"

    if not hl_list and not desc_list:
        ads_rows = _read_csv_dicts(_inputs_dir(root) / "ads_assets.csv")
        source = "ads_assets_csv"
        seen_h: set[str] = set()
        seen_d: set[str] = set()
        for r in ads_rows:
            for part in str(r.get("headlines") or "").split("|"):
                p = _clean_text(part)
                if p and p.lower() not in seen_h:
                    seen_h.add(p.lower())
                    hl_list.append(p)
            for part in str(r.get("descriptions") or "").split("|"):
                p = _clean_text(part)
                if p and p.lower() not in seen_d:
                    seen_d.add(p.lower())
                    desc_list.append(p)

    if not hl_list and not desc_list:
        raise ValueError("Provide headlines/descriptions or import inputs/google_ads/ads_assets.csv first.")

    kw_list = _coerce_lines(bidding_keywords)
    if not kw_list:
        kw_rows = _read_csv_dicts(_inputs_dir(root) / "keywords.csv")
        kw_list = [_clean_text(r.get("keyword") or "") for r in kw_rows if _clean_text(r.get("keyword") or "")]
    if not kw_list:
        kw_list = [p["name"] for p in (ctx.get("catalog") or [])[:5] if p.get("name")]

    kw_tokens: set[str] = set()
    for kw in kw_list:
        for tok in re.findall(r"[a-z0-9]{3,}", kw.lower()):
            if tok not in _BRAND_STOPWORDS:
                kw_tokens.add(tok)

    all_angles = ("brand", "benefit", "social_proof", "offer", "urgency_cta", "material_spec", "keyword_match")
    angle_counts: dict[str, int] = {a: 0 for a in all_angles}

    audited_headlines: list[dict[str, Any]] = []
    generic_weak: list[str] = []
    for idx, h_txt in enumerate(hl_list, start=1):
        clen = len(h_txt)
        over = clen > 30
        angles = _classify_copy_angles(h_txt, brand_tokens, kw_tokens)
        is_weak = bool(_GENERIC_WEAK_RE.match(h_txt)) or (len(h_txt.split()) <= 2 and not angles)
        if is_weak:
            generic_weak.append(h_txt)
        for a in angles:
            angle_counts[a] += 1
        audited_headlines.append({
            "index": idx,
            "text": h_txt,
            "char_count": clen,
            "limit": 30,
            "over_limit": over,
            "excess_chars": max(0, clen - 30),
            "angles": angles,
            "is_generic_weak": is_weak,
        })

    audited_descriptions: list[dict[str, Any]] = []
    for idx, d_txt in enumerate(desc_list, start=1):
        clen = len(d_txt)
        over = clen > 90
        angles = _classify_copy_angles(d_txt, brand_tokens, kw_tokens)
        for a in angles:
            angle_counts[a] += 1
        audited_descriptions.append({
            "index": idx,
            "text": d_txt,
            "char_count": clen,
            "limit": 90,
            "over_limit": over,
            "excess_chars": max(0, clen - 90),
            "angles": angles,
        })

    # Near-duplicate detection (> 0.75 Jaccard overlap)
    def _tokset(s: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]{2,}", s.lower()))

    duplicates: list[dict[str, Any]] = []
    hl_toks = [_tokset(h["text"]) for h in audited_headlines]
    for i in range(len(audited_headlines)):
        for j in range(i + 1, len(audited_headlines)):
            a, b = hl_toks[i], hl_toks[j]
            if not a or not b:
                continue
            jacc = len(a & b) / len(a | b)
            if jacc > 0.75:
                duplicates.append({
                    "a": audited_headlines[i]["text"],
                    "b": audited_headlines[j]["text"],
                    "jaccard": round(jacc, 3),
                })

    # Keyword inclusion rate across bidding_keywords
    combined_copy_low = " ".join([h["text"] for h in audited_headlines] + [d["text"] for d in audited_descriptions]).lower()
    matched_kws = []
    for kw in kw_list:
        ktoks = [t for t in re.findall(r"[a-z0-9]{3,}", kw.lower()) if t not in _BRAND_STOPWORDS]
        if not ktoks:
            continue
        if kw.lower() in combined_copy_low or all(t in combined_copy_low for t in ktoks):
            matched_kws.append(kw)
    kw_rate = round(len(matched_kws) / len(kw_list), 3) if kw_list else 0.0

    core_6 = ("brand", "benefit", "social_proof", "offer", "urgency_cta", "material_spec")
    covered_6 = [a for a in core_6 if angle_counts.get(a, 0) > 0]
    missing_angles = [a for a in core_6 if angle_counts.get(a, 0) == 0]

    over_hl = [h for h in audited_headlines if h["over_limit"]]
    over_desc = [d for d in audited_descriptions if d["over_limit"]]

    # Score (0..100)
    total_assets = max(1, len(audited_headlines) + len(audited_descriptions))
    len_violations = len(over_hl) + len(over_desc)
    len_pts = max(0.0, 25.0 * (1.0 - (len_violations / total_assets)))
    angle_pts = 25.0 * (len(covered_6) / len(core_6))
    kw_pts = 20.0 * kw_rate if kw_list else 15.0
    dup_pts = max(0.0, 15.0 - 5.0 * len(duplicates))
    breadth_pts = min(15.0, (len(audited_headlines) / 10.0) * 10.0 + (len(audited_descriptions) / 3.0) * 5.0)
    breadth_pts = max(0.0, breadth_pts - 4.0 * len(generic_weak))
    score = max(0, min(100, int(round(len_pts + angle_pts + kw_pts + dup_pts + breadth_pts))))

    recommendations: list[str] = []
    if over_hl:
        recommendations.append(f"Trim {len(over_hl)} headline(s) over 30 characters so Google Ads does not truncate or reject them.")
    if over_desc:
        recommendations.append(f"Shorten {len(over_desc)} description(s) over 90 characters.")
    if duplicates:
        recommendations.append(f"Replace {len(duplicates)} near-duplicate headline pair(s) (>75% word overlap) with distinct angle variants.")
    if missing_angles:
        recommendations.append(f"Add missing RSA angles in Creative Studio (#creative-google): {', '.join(missing_angles)}.")
    if generic_weak:
        recommendations.append(f"Replace generic lines ({', '.join(generic_weak[:3])}) with concrete specs, numbers, or proof.")
    if kw_list and kw_rate < 0.5:
        recommendations.append(f"Increase bidding keyword coverage in headlines (currently {round(kw_rate * 100)}%).")
    if len(audited_headlines) < 10:
        recommendations.append(f"Expand RSA from {len(audited_headlines)} to 12-15 headlines covering all 6 angles.")
    if not recommendations:
        recommendations.append("Strong RSA asset diversity and length compliance; send top themes to Creative Desk for seasonal refresh.")

    result = _clean_obj({
        "ok": True,
        "source": source,
        "audited_at": _now_iso(),
        "score": score,
        "headlines_count": len(audited_headlines),
        "descriptions_count": len(audited_descriptions),
        "over_limit_headlines": len(over_hl),
        "over_limit_descriptions": len(over_desc),
        "headlines": audited_headlines,
        "descriptions": audited_descriptions,
        "angle_coverage": angle_counts,
        "missing_angles": missing_angles,
        "duplicates": duplicates,
        "generic_weak": generic_weak,
        "keyword_inclusion_rate": kw_rate,
        "keyword_inclusion_pct": round(kw_rate * 100.0, 1),
        "matched_keywords": matched_kws,
        "bidding_keywords_checked": kw_list,
        "recommendations": recommendations,
        "creative_target_hash": "#creative-google",
    })

    _write_json_atomic(_desk_dir(root) / "headline_audit.json", result)
    return result


# ------------------------------------------------------------------ Merchant Center 70-Char Title Optimizer

_MATERIAL_TERMS: tuple[str, ...] = (
    "18k gold", "14k gold", "22k gold", "925 sterling silver", "sterling silver",
    "stainless steel", "18k", "14k", "925", "gold plated", "rose gold", "gold",
    "silver", "titanium", "platinum", "brass", "copper", "silicone", "organic cotton",
    "cotton", "linen", "leather", "glass", "borosilicate", "ceramic", "bamboo",
)
_COLOR_TERMS: tuple[str, ...] = (
    "matte black", "rose gold", "cobalt blue", "navy blue", "sky blue", "emerald green",
    "black", "white", "blue", "red", "green", "pink", "beige", "ivory", "brown",
    "grey", "gray", "clear", "silver", "gold",
)


def _extract_title_attrs(item: dict[str, str], default_brand: str) -> dict[str, str]:
    title = _clean_text(item.get("title") or "")
    brand = _clean_text(item.get("brand") or default_brand)
    raw_ptype = _clean_text(item.get("product_type") or "")
    if ">" in raw_ptype:
        raw_ptype = raw_ptype.split(">")[-1].strip()
    combined = " ".join([
        title,
        raw_ptype,
        _clean_text(item.get("what_it_is") or ""),
        _clean_text(item.get("key_features") or ""),
        _clean_text(item.get("core_benefit") or ""),
    ])
    low = combined.lower()

    # Material
    material = ""
    for m in _MATERIAL_TERMS:
        if re.search(rf"\b{re.escape(m)}\b", low):
            material = m.title() if len(m) > 3 else m.upper()
            break

    # Colour (prefer non-overlapping with material when both exist)
    colour = ""
    for c in _COLOR_TERMS:
        if re.search(rf"\b{re.escape(c)}\b", low) and c.lower() != material.lower():
            colour = c.title()
            break

    # Size / Fit / Capacity
    size_fit = ""
    m_sz = re.search(r"\b(\d+(?:\.\d+)?\s*(?:ml|l|oz|kg|g|mm|cm|inch|in|m)\b|pack\s+of\s+\d+|set\s+of\s+\d+|size\s+[xsml0-9]+|adjustable|compact)\b", combined, re.I)
    if m_sz:
        size_fit = m_sz.group(1).strip()

    # Model number
    model = ""
    m_mod = re.search(r"\b([A-Z]{1,4}[- ]?\d{2,5}[A-Z]?|Pro\s+\d+|V\d+|Gen\s+\d+|MK[- ]?\d+)\b", title)
    if m_mod and m_mod.group(1).lower() not in (material.lower(), size_fit.lower()):
        model = m_mod.group(1).strip()

    # Product Type: strip brand, size, material, colour, model tokens before picking core noun phrase
    ptype = raw_ptype
    if not ptype or ptype.lower() in ("d2c ecommerce", "ecommerce"):
        cleaned = title
        for rem_tok in (brand, size_fit, material, colour, model):
            if rem_tok:
                cleaned = re.sub(rf"(?i)\b{re.escape(rem_tok)}\b", " ", cleaned)
        words = [w for w in re.sub(r"\s+", " ", cleaned).strip(" -|").split() if len(w) > 1]
        ptype = " ".join(words[-2:]) if len(words) >= 2 else (words[0] if words else title)

    # Key Feature: from key_features or remaining descriptive words in title
    feat_raw = _clean_text(item.get("key_features") or item.get("core_benefit") or "")
    if feat_raw:
        feat_parts = [p.strip() for p in re.split(r"[,;|]", feat_raw) if p.strip()]
        key_feature = feat_parts[0][:38] if feat_parts else ""
    else:
        # Extract descriptive tokens from title not already captured
        used_low = f"{brand} {ptype} {material} {colour} {size_fit} {model}".lower()
        rem = [w for w in re.findall(r"[A-Za-z0-9-]+", title) if w.lower() not in used_low and len(w) >= 3]
        key_feature = " ".join(rem[:3])

    return {
        "product_type": _clean_text(ptype),
        "material": _clean_text(material),
        "colour": _clean_text(colour),
        "size_fit": _clean_text(size_fit),
        "model": _clean_text(model),
        "key_feature": _clean_text(key_feature),
        "brand": _clean_text(brand),
    }


def _assemble_title(parts: list[str], max_len: int = 150) -> str:
    """Join non-empty unique title segments cleanly under max_len with zero em dashes."""
    out_parts: list[str] = []
    seen_words: set[str] = set()
    for part in parts:
        p = _clean_text(part)
        if not p:
            continue
        toks = [t.lower() for t in re.findall(r"[a-z0-9]+", p)]
        if toks and all(t in seen_words for t in toks):
            continue
        out_parts.append(p)
        seen_words.update(toks)
    joined = " - ".join(out_parts) if len(out_parts) <= 2 else " ".join(out_parts)
    joined = re.sub(r"\s+", " ", joined).strip(" -|")
    if len(joined) > max_len:
        cut = joined[:max_len].rsplit(" ", 1)[0].strip(" -|")
        joined = cut or joined[:max_len]
    return _clean_text(joined)


def optimize_product_titles(root: Path, vertical: str = "general") -> dict[str, Any]:
    """Optimize Merchant Center product titles using the 2026 front-loaded 70-char formula."""
    root = Path(root)
    vert = str(vertical or "general").strip().lower()
    if vert not in VERTICALS:
        raise ValueError(f"vertical must be one of {', '.join(VERTICALS)}")

    ctx = _load_brand_context(root)
    default_brand = ctx.get("brand_name") or root.name
    catalog = _load_catalog_for_titles(root)
    if not catalog:
        raise ValueError("No products found in inputs/google_ads/feed.csv or Brand Brain catalog.")

    optimized_items: list[dict[str, Any]] = []
    for item in catalog:
        orig = _clean_text(item.get("title") or "")
        attrs = _extract_title_attrs(item, default_brand)

        if vert in ("general", "jewelry_accessories"):
            # Product Type -> Material -> Colour -> Fit/Size -> Key Feature -> Brand (last)
            seq = [
                attrs["product_type"],
                attrs["material"],
                attrs["colour"],
                attrs["size_fit"],
                attrs["key_feature"],
                attrs["brand"],
            ]
        elif vert == "fashion_apparel":
            # Brand + Product Type + Key Feature + Model + Colour/Size
            seq = [
                attrs["brand"],
                attrs["product_type"],
                attrs["key_feature"],
                attrs["model"],
                attrs["colour"],
                attrs["size_fit"],
            ]
        elif vert == "electronics":
            # Brand + Model Number + Product Type + Colour
            seq = [
                attrs["brand"],
                attrs["model"],
                attrs["product_type"],
                attrs["colour"],
                attrs["key_feature"],
            ]
        else:  # seasonal
            # Brand + Attributes + Product Type
            seq = [
                attrs["brand"],
                attrs["key_feature"],
                attrs["material"],
                attrs["colour"],
                attrs["product_type"],
            ]

        opt_title = _assemble_title(seq, max_len=150)
        first_70 = opt_title[:70]
        f70_low = first_70.lower()

        # Score first-70 character commercial density (0..100)
        pts = 0
        if attrs["product_type"] and any(w in f70_low for w in attrs["product_type"].lower().split()[:2]):
            pts += 35
        if attrs["material"] and attrs["material"].lower() in f70_low:
            pts += 20
        elif attrs["model"] and attrs["model"].lower() in f70_low:
            pts += 20
        if attrs["key_feature"] and any(w in f70_low for w in attrs["key_feature"].lower().split()[:2]):
            pts += 20
        if (attrs["colour"] and attrs["colour"].lower() in f70_low) or (attrs["size_fit"] and attrs["size_fit"].lower() in f70_low):
            pts += 15
        if len(opt_title) <= 150 and len(opt_title) >= 25:
            pts += 10
        f70_score = max(0, min(100, pts))

        diff_tags: list[str] = []
        if attrs["product_type"]:
            diff_tags.append("front_loaded_type" if vert in ("general", "jewelry_accessories") else "vertical_formula_applied")
        if attrs["material"]:
            diff_tags.append("material_surfaced")
        if attrs["colour"]:
            diff_tags.append("colour_surfaced")
        if attrs["size_fit"]:
            diff_tags.append("size_fit_surfaced")
        if vert in ("general", "jewelry_accessories") and attrs["brand"]:
            diff_tags.append("brand_placed_last")
        if len(opt_title) <= 150:
            diff_tags.append("within_150_chars")

        optimized_items.append({
            "id": item.get("id") or "",
            "source": item.get("source") or "brand_brain",
            "original_title": orig,
            "optimized_title": opt_title,
            "char_count": len(opt_title),
            "first_70_preview": first_70,
            "first_70_score": f70_score,
            "diff_tags": diff_tags,
            "attributes": attrs,
        })

    avg_score = round(sum(x["first_70_score"] for x in optimized_items) / len(optimized_items), 1)
    payload = _clean_obj({
        "ok": True,
        "vertical": vert,
        "updated_at": _now_iso(),
        "count": len(optimized_items),
        "avg_first_70_score": avg_score,
        "items": optimized_items,
    })
    _write_json_atomic(_desk_dir(root) / "title_optimizations.json", payload)
    return payload
