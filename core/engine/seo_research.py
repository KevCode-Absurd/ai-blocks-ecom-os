"""D2C E-Commerce SEO Intelligence Engine (inspired by every-app/open-seo).

Tailored specifically for D2C brands and agencies (zero B2B backlink bloat):
  1. Commercial Collection & PDP Keyword Research (DataForSEO BYOK with hard USD monthly cap,
     plus zero-cost Store/GSC/Google Ads seed mining on Day 1).
  2. Competitor Collection & Organic Revenue Spy (classifies /collections/, /products/, /blogs/
     and surfaces high-intent gaps where competitors rank top-10 and you do not).
  3. Money-Keyword Rank Tracker (Top 25-50 collection & hero SKU terms with delta tracking).
  4. Paid vs. Organic Cannibalization & CAC-Saver Audit (cross-checks DuckDB Google Ads search
     spend against GSC & tracked organic ranks to flag saveable CPC spend and missing collection pages).

Persists brand-scoped state atomically under `<root>/outputs/seo_desk/research.json`.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core import env_util
from core.engine import desk_common

DATAFORSEO_BASE = "https://api.dataforseo.com/v3"
DEFAULT_CAP_USD = 10.0
DEFAULT_LOCATION = 2356  # India default; overridden by brand currency (USD -> 2840, GBP -> 2826, etc.)
DEFAULT_LANGUAGE = "en"
MAX_TRACKED_KEYWORDS = 100
MAX_SAVED_KEYWORDS = 300
MAX_COMPETITOR_ROWS = 150

CURRENCY_TO_LOCATION: dict[str, int] = {
    "INR": 2356,
    "USD": 2840,
    "GBP": 2826,
    "CAD": 2124,
    "AUD": 2036,
    "AED": 2784,
    "EUR": 2276,
    "SGD": 2702,
}

LOCATION_LABELS: dict[int, str] = {
    2356: "India",
    2840: "United States",
    2826: "United Kingdom",
    2124: "Canada",
    2036: "Australia",
    2784: "United Arab Emirates",
    2276: "Germany",
    2702: "Singapore",
}

ESTIMATED_CALL_COST_USD: dict[str, float] = {
    "keyword_ideas": 0.05,
    "competitor_spy": 0.06,
    "rank_check": 0.004,  # per keyword live organic SERP
}

_BUY_HINTS = (
    "buy", "online", "price", "shop", "store", "order", "discount", "sale",
    "best", "near me", "under ", "for women", "for men", "for kids", "gift",
    "set", "pack", "combo", "kit", "delivery",
)
_COMPARE_HINTS = ("vs", "versus", "alternative", "alternatives", "review", "reviews", "compare")
_INFO_HINTS = ("how to", "what is", "why ", "guide", "meaning", "tips", "benefits", "side effects", "diy")

Fetcher = Callable[[str, dict[str, Any], str], dict[str, Any]]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _state_path(root: Path) -> Path:
    return desk_common.desk_dir(root, "seo_desk") / "research.json"


def _brand_meta(root: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {"name": Path(root).name, "currency": "INR", "domain": ""}
    cfg_path = Path(root) / "brand.yaml"
    if cfg_path.is_file():
        try:
            import yaml

            raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            if isinstance(raw, dict):
                meta["name"] = str(raw.get("name") or raw.get("brand_name") or meta["name"])
                meta["currency"] = str(raw.get("currency") or "INR").upper()
                url = str(raw.get("website") or raw.get("store_url") or raw.get("domain") or "").strip()
                if url:
                    meta["domain"] = _clean_domain(url)
        except Exception:
            pass
    env = env_util.parse_env_file(Path(root) / ".env")
    if not meta["domain"]:
        shop = str(env.get("SHOPIFY_STORE_URL") or env.get("STORE_URL") or "").strip()
        if shop:
            meta["domain"] = _clean_domain(shop)
    return meta


def _clean_domain(raw: str) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return ""
    if "://" not in s:
        s = "https://" + s
    host = urllib.parse.urlsplit(s).netloc or ""
    host = host.split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    if not re.match(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$", host):
        return ""
    return host


def _dataforseo_auth(root: Path) -> tuple[str | None, str]:
    """Return (Basic auth header value or None, credential source label). Never returns raw secrets."""
    env = env_util.parse_env_file(Path(root) / ".env")
    api_key = str(env.get("DATAFORSEO_API_KEY") or "").strip()
    if api_key:
        if ":" in api_key:
            tok = base64.b64encode(api_key.encode("utf-8")).decode("ascii")
            return f"Basic {tok}", "DATAFORSEO_API_KEY"
        return f"Basic {api_key}", "DATAFORSEO_API_KEY"
    login = str(env.get("DATAFORSEO_LOGIN") or "").strip()
    pw = str(env.get("DATAFORSEO_PASSWORD") or "").strip()
    if login and pw:
        tok = base64.b64encode(f"{login}:{pw}".encode("utf-8")).decode("ascii")
        return f"Basic {tok}", "DATAFORSEO_LOGIN"
    return None, ""


def _default_state(root: Path) -> dict[str, Any]:
    meta = _brand_meta(root)
    loc = CURRENCY_TO_LOCATION.get(meta["currency"], DEFAULT_LOCATION)
    return {
        "schema": 1,
        "updated_at": "",
        "settings": {
            "monthly_cap_usd": DEFAULT_CAP_USD,
            "location_code": loc,
            "language_code": DEFAULT_LANGUAGE,
            "domain": meta["domain"],
            "competitors": [],
        },
        "spend": {
            "month": _month_key(),
            "used_usd": 0.0,
            "calls": 0,
            "history": [],
        },
        "keywords": [],
        "competitor_gaps": [],
        "competitor_summary": {},
        "tracked": [],
        "overlap": {
            "updated_at": "",
            "cannibalization": [],
            "missing_organic": [],
            "est_monthly_savings": 0.0,
            "paid_terms_checked": 0,
            "organic_terms_checked": 0,
        },
    }


def _load(root: Path) -> dict[str, Any]:
    base = _default_state(root)
    saved = desk_common.read_json(_state_path(root), {})
    if not isinstance(saved, dict) or not saved:
        return base
    out = dict(base)
    for key in ("updated_at", "keywords", "competitor_gaps", "competitor_summary", "tracked"):
        if key in saved:
            out[key] = saved[key]
    if isinstance(saved.get("settings"), dict):
        out["settings"] = {**base["settings"], **saved["settings"]}
    if isinstance(saved.get("spend"), dict):
        sp = {**base["spend"], **saved["spend"]}
        if sp.get("month") != _month_key():
            sp = {"month": _month_key(), "used_usd": 0.0, "calls": 0, "history": sp.get("history", [])[-20:]}
        out["spend"] = sp
    if isinstance(saved.get("overlap"), dict):
        out["overlap"] = {**base["overlap"], **saved["overlap"]}
    return out


def _save(root: Path, data: dict[str, Any]) -> dict[str, Any]:
    data["updated_at"] = _now_iso()
    cleaned = desk_common.clean_obj(data)
    desk_common.write_json(_state_path(root), cleaned)
    return cleaned


def _record_spend(state: dict[str, Any], action: str, cost_usd: float) -> None:
    sp = state.setdefault("spend", {"month": _month_key(), "used_usd": 0.0, "calls": 0, "history": []})
    if sp.get("month") != _month_key():
        sp["month"] = _month_key()
        sp["used_usd"] = 0.0
        sp["calls"] = 0
    sp["used_usd"] = round(float(sp.get("used_usd") or 0.0) + max(0.0, float(cost_usd)), 4)
    sp["calls"] = int(sp.get("calls") or 0) + 1
    hist = list(sp.get("history") or [])
    hist.append({"at": _now_iso(), "action": action, "cost_usd": round(float(cost_usd), 4)})
    sp["history"] = hist[-30:]


def _check_budget(state: dict[str, Any], est_cost: float) -> None:
    cap = float(state.get("settings", {}).get("monthly_cap_usd", DEFAULT_CAP_USD))
    used = float(state.get("spend", {}).get("used_usd", 0.0))
    if cap > 0 and used + est_cost > cap + 1e-6:
        raise ValueError(
            f"Monthly DataForSEO cap reached (${used:.2f} of ${cap:.2f} used). "
            "Raise the cap in Settings or run zero-cost Store & Ads seed mining."
        )


def _default_fetcher(endpoint: str, payload: dict[str, Any], auth_header: str) -> dict[str, Any]:
    url = f"{DATAFORSEO_BASE}/{endpoint.lstrip('/')}"
    body = json.dumps([payload]).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": auth_header,
            "Content-Type": "application/json",
            "User-Agent": "AIBlocks-D2C-Town/2.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"DataForSEO HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach DataForSEO API: {exc.reason}") from exc


def classify_d2c_intent(keyword: str, url: str = "") -> tuple[str, str]:
    """Classify a keyword into D2C e-commerce intent + recommended Shopify/store page type."""
    kw = str(keyword or "").strip().lower()
    path = urllib.parse.urlsplit(str(url or "")).path.lower()
    if "/products/" in path or "/product/" in path:
        return "pdp_transactional", "Product page (PDP)"
    if "/collections/" in path or "/category/" in path:
        return "collection", "Collection page"
    if any(h in kw for h in _COMPARE_HINTS):
        return "comparison", "Comparison / vs page"
    if any(h in kw for h in _INFO_HINTS):
        return "informational", "Buying guide / blog"
    words = kw.split()
    if any(h in kw for h in _BUY_HINTS) or len(words) >= 4:
        return "pdp_transactional", "Product page (PDP)"
    return "collection", "Collection page"


def classify_url_kind(url: str) -> str:
    path = urllib.parse.urlsplit(str(url or "")).path.lower()
    if "/collections/" in path or "/category/" in path or "/shop/" in path:
        return "collection"
    if "/products/" in path or "/product/" in path or "/p/" in path:
        return "product"
    if "/blogs/" in path or "/blog/" in path or "/guide" in path:
        return "blog"
    if path in ("", "/"):
        return "home"
    return "page"


def score_d2c_opportunity(volume: int, cpc: float, kd: float, intent: str) -> int:
    """0-100 D2C commercial opportunity score prioritizing high-intent low-difficulty buyer terms."""
    vol = max(0, int(volume or 0))
    cpc_val = max(0.0, float(cpc or 0.0))
    diff = max(0.0, min(100.0, float(kd if kd is not None else 35.0)))
    vol_score = min(40.0, (vol / 2500.0) * 40.0) if vol < 2500 else 40.0
    cpc_score = min(22.0, cpc_val * 7.5)
    ease_score = max(0.0, (100.0 - diff) * 0.28)
    intent_bonus = {
        "pdp_transactional": 12.0,
        "collection": 10.0,
        "comparison": 8.0,
        "informational": 2.0,
    }.get(intent, 5.0)
    return max(1, min(100, int(round(vol_score + cpc_score + ease_score + intent_bonus))))


def _read_gsc_queries(root: Path) -> dict[str, dict[str, Any]]:
    """Read imported or pulled GSC query rows from existing seo_launch state if present."""
    out: dict[str, dict[str, Any]] = {}
    launch_path = desk_common.desk_dir(root, "seo_desk") / "launch.json"
    data = desk_common.read_json(launch_path, {})
    gsc = data.get("gsc") if isinstance(data, dict) else None
    rows = []
    if isinstance(gsc, dict):
        for bucket in ("queries", "rows", "top_queries", "striking_distance", "non_brand"):
            items = gsc.get(bucket)
            if isinstance(items, list):
                rows.extend(items)
    for row in rows:
        if not isinstance(row, dict):
            continue
        q = str(row.get("query") or row.get("keyword") or "").strip().lower()
        if not q:
            continue
        pos = float(row.get("position") or row.get("avg_position") or 0.0)
        clicks = int(row.get("clicks") or 0)
        impr = int(row.get("impressions") or 0)
        prev = out.get(q)
        if prev is None or impr > prev["impressions"]:
            out[q] = {
                "query": q,
                "position": round(pos, 1) if pos > 0 else None,
                "clicks": clicks,
                "impressions": impr,
                "url": str(row.get("page") or row.get("url") or ""),
            }
    return out


def _read_duckdb_paid_terms(root: Path) -> list[dict[str, Any]]:
    """Read Google Ads search terms & product/collection terms from warehouse.duckdb (read-only, safe)."""
    db_path = Path(root) / "warehouse.duckdb"
    if not db_path.is_file():
        return []
    try:
        from core.memory.warehouse import open_db

        con = open_db(db_path, read_only=True)
    except Exception:
        return []
    terms: list[dict[str, Any]] = []
    try:
        tables = {r[0].lower() for r in con.execute("SHOW TABLES").fetchall()}
        for tbl in ("google_search_terms", "gads_search_terms", "search_terms"):
            if tbl not in tables:
                continue
            cols = [r[0].lower() for r in con.execute(f"DESCRIBE {tbl}").fetchall()]
            q_col = next((c for c in ("search_term", "query", "keyword", "term") if c in cols), None)
            sp_col = next((c for c in ("spend", "cost", "cost_inr", "cost_usd") if c in cols), None)
            clk_col = next((c for c in ("clicks",) if c in cols), None)
            conv_col = next((c for c in ("conversions", "orders", "purchases") if c in cols), None)
            if not q_col or not sp_col:
                continue
            clk_expr = f"SUM(COALESCE({clk_col}, 0))" if clk_col else "0"
            conv_expr = f"SUM(COALESCE({conv_col}, 0))" if conv_col else "0"
            rows = con.execute(
                f"SELECT LOWER(TRIM({q_col})) AS q, SUM(COALESCE({sp_col}, 0)) AS sp, "
                f"{clk_expr} AS clk, {conv_expr} AS conv "
                f"FROM {tbl} WHERE {q_col} IS NOT NULL AND TRIM({q_col}) <> '' "
                f"GROUP BY 1 ORDER BY 2 DESC LIMIT 120"
            ).fetchall()
            for q, sp, clk, conv in rows:
                terms.append({
                    "keyword": str(q),
                    "paid_spend": round(float(sp or 0.0), 2),
                    "paid_clicks": int(clk or 0),
                    "paid_conversions": round(float(conv or 0.0), 2),
                })
            if terms:
                break
    except Exception:
        pass
    finally:
        try:
            con.close()
        except Exception:
            pass
    return terms


_DOC_HEADING_NOISE = (
    "rules", "what makes", "status tag", "price band", "where and how", "how to use",
    "best sellers and", "named collection", "overview", "checklist", "notes", "template",
    "editing", "changelog", "summary", "sources", "voice", "guardrail",
)


def _read_duckdb_catalog_seeds(root: Path) -> list[dict[str, Any]]:
    """Read real store category + product terms from warehouse.duckdb (brand-agnostic, read-only)."""
    db_path = Path(root) / "warehouse.duckdb"
    if not db_path.is_file():
        return []
    try:
        from core.memory.warehouse import open_db

        con = open_db(db_path, read_only=True)
    except Exception:
        return []
    seeds: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        tables = {r[0].lower() for r in con.execute("SHOW TABLES").fetchall()}
        if "category_margins" in tables:
            cols = {r[0].lower() for r in con.execute("DESCRIBE category_margins").fetchall()}
            if "product_group" in cols and "product_type" in cols:
                for grp, ptype in con.execute(
                    "SELECT DISTINCT product_group, product_type FROM category_margins "
                    "WHERE product_type IS NOT NULL AND TRIM(product_type) <> '' LIMIT 40"
                ).fetchall():
                    g = re.sub(r"\s+", " ", str(grp or "")).strip().lower()
                    p = re.sub(r"\s+", " ", str(ptype or "")).strip().lower()
                    p = re.sub(r"\s*[-/]\s*[a-z]{2,4}$", "", p).strip()
                    kw = f"{g} {p}".strip() if g and g not in p and g not in ("other", "all", "misc") else p
                    if kw and kw not in seen and len(kw) >= 4:
                        seen.add(kw)
                        seeds.append({"keyword": kw, "source": "store_catalog", "intent": "collection", "page_type": "Collection page"})
        if "sku_cogs_master" in tables and len(seeds) < 35:
            cols = {r[0].lower() for r in con.execute("DESCRIBE sku_cogs_master").fetchall()}
            if "product_title" in cols:
                for (title,) in con.execute(
                    "SELECT DISTINCT product_title FROM sku_cogs_master "
                    "WHERE product_title IS NOT NULL AND TRIM(product_title) <> '' LIMIT 30"
                ).fetchall():
                    kw = re.sub(r"\s+", " ", str(title or "")).strip().lower()
                    if kw and kw not in seen and 4 <= len(kw) <= 55:
                        seen.add(kw)
                        seeds.append({"keyword": kw, "source": "store_catalog", "intent": "pdp_transactional", "page_type": "Product page (PDP)"})
    except Exception:
        pass
    finally:
        try:
            con.close()
        except Exception:
            pass
    return seeds


def _mine_zero_cost_seeds(root: Path) -> list[dict[str, Any]]:
    """Generate real D2C keyword candidates at $0 from GSC, Google Ads, DuckDB catalog, and Brand Brain."""
    gsc = _read_gsc_queries(root)
    paid = _read_duckdb_paid_terms(root)
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []

    for item in paid[:60]:
        kw = item["keyword"]
        if kw in seen:
            continue
        seen.add(kw)
        intent, page_type = classify_d2c_intent(kw)
        g = gsc.get(kw)
        cpc = round(item["paid_spend"] / max(1, item["paid_clicks"]), 2) if item["paid_clicks"] else 0.0
        vol = int((g["impressions"] if g else item["paid_clicks"] * 12) or 100)
        rows.append({
            "keyword": kw,
            "volume": vol,
            "cpc": cpc,
            "kd": 32,
            "intent": intent,
            "page_type": page_type,
            "opportunity": score_d2c_opportunity(vol, cpc, 32, intent),
            "source": "google_ads",
            "organic_rank": g["position"] if g else None,
            "paid_spend": item["paid_spend"],
        })

    for kw, g in sorted(gsc.items(), key=lambda kv: kv[1]["impressions"], reverse=True)[:80]:
        if kw in seen:
            continue
        seen.add(kw)
        intent, page_type = classify_d2c_intent(kw, g.get("url", ""))
        vol = max(10, int(g.get("impressions") or 0))
        rows.append({
            "keyword": kw,
            "volume": vol,
            "cpc": 0.0,
            "kd": 28,
            "intent": intent,
            "page_type": page_type,
            "opportunity": score_d2c_opportunity(vol, 0.5, 28, intent),
            "source": "gsc",
            "organic_rank": g.get("position"),
            "paid_spend": 0.0,
        })

    for cat in _read_duckdb_catalog_seeds(root):
        kw = cat["keyword"]
        if kw in seen:
            continue
        seen.add(kw)
        rows.append({
            "keyword": kw,
            "volume": 0,
            "cpc": 0.0,
            "kd": None,
            "intent": cat["intent"],
            "page_type": cat["page_type"],
            "opportunity": score_d2c_opportunity(400, 1.0, 28, cat["intent"]),
            "source": "store_catalog",
            "organic_rank": None,
            "paid_spend": 0.0,
        })

    # Fallback: mine product/collection names from brand_brain/ if store has no GSC, paid, or catalog rows yet
    if not rows:
        bb_dir = Path(root) / "brand_brain"
        if bb_dir.is_dir():
            for md in sorted(bb_dir.glob("*.md"))[:6]:
                text = md.read_text(encoding="utf-8", errors="replace")
                for line in text.splitlines():
                    m = re.match(r"^\s*(?:#{1,3}|[-*])\s+([A-Za-z0-9][A-Za-z0-9 &/-]{4,48})\s*$", line)
                    if not m:
                        continue
                    term = re.sub(r"\s+", " ", m.group(1)).strip().lower()
                    if term in seen or len(term.split()) < 2 or any(noise in term for noise in _DOC_HEADING_NOISE):
                        continue
                    seen.add(term)
                    intent, page_type = classify_d2c_intent(term)
                    rows.append({
                        "keyword": term,
                        "volume": 0,
                        "cpc": 0.0,
                        "kd": None,
                        "intent": intent,
                        "page_type": page_type,
                        "opportunity": score_d2c_opportunity(300, 0.8, 30, intent),
                        "source": "brand_brain",
                        "organic_rank": None,
                        "paid_spend": 0.0,
                    })
                    if len(rows) >= 25:
                        break
    rows.sort(key=lambda r: (r["opportunity"], r["volume"]), reverse=True)
    return rows[:MAX_SAVED_KEYWORDS]


def get_state(root: Path) -> dict[str, Any]:
    """Read-only state for the D2C SEO Research & Competitor Spy tab (zero external calls)."""
    state = _load(root)
    auth_header, auth_source = _dataforseo_auth(root)
    meta = _brand_meta(root)
    loc = int(state["settings"].get("location_code") or DEFAULT_LOCATION)
    tracked = list(state.get("tracked") or [])
    top3 = sum(1 for t in tracked if isinstance(t.get("rank"), (int, float)) and 1 <= t["rank"] <= 3)
    page1 = sum(1 for t in tracked if isinstance(t.get("rank"), (int, float)) and 1 <= t["rank"] <= 10)
    striking = sum(1 for t in tracked if isinstance(t.get("rank"), (int, float)) and 11 <= t["rank"] <= 20)
    return {
        "ok": True,
        "brand": meta,
        "dataforseo": {
            "configured": bool(auth_header),
            "source": auth_source,
            "monthly_cap_usd": float(state["settings"].get("monthly_cap_usd", DEFAULT_CAP_USD)),
            "used_usd": float(state["spend"].get("used_usd", 0.0)),
            "calls": int(state["spend"].get("calls", 0)),
            "month": state["spend"].get("month") or _month_key(),
        },
        "settings": {
            **state["settings"],
            "location_label": LOCATION_LABELS.get(loc, str(loc)),
            "locations": [{"code": k, "label": v} for k, v in LOCATION_LABELS.items()],
        },
        "summary": {
            "saved_keywords": len(state.get("keywords") or []),
            "competitor_gaps": len(state.get("competitor_gaps") or []),
            "tracked_count": len(tracked),
            "top3": top3,
            "page1": page1,
            "striking_distance": striking,
            "cannibalization_count": len(state.get("overlap", {}).get("cannibalization") or []),
            "est_monthly_savings": float(state.get("overlap", {}).get("est_monthly_savings") or 0.0),
        },
        "keywords": state.get("keywords") or [],
        "competitor_gaps": state.get("competitor_gaps") or [],
        "competitor_summary": state.get("competitor_summary") or {},
        "tracked": tracked,
        "overlap": state.get("overlap") or {},
        "updated_at": state.get("updated_at") or "",
    }


def save_settings(
    root: Path,
    *,
    monthly_cap_usd: float | None = None,
    location_code: int | None = None,
    language_code: str | None = None,
    domain: str | None = None,
    competitors: list[str] | None = None,
) -> dict[str, Any]:
    state = _load(root)
    st = state["settings"]
    if monthly_cap_usd is not None:
        cap = max(0.5, min(500.0, float(monthly_cap_usd)))
        st["monthly_cap_usd"] = round(cap, 2)
    if location_code is not None:
        st["location_code"] = int(location_code)
    if language_code is not None and str(language_code).strip():
        st["language_code"] = str(language_code).strip().lower()[:8]
    if domain is not None:
        cleaned = _clean_domain(domain)
        if domain.strip() and not cleaned:
            raise ValueError(f"Invalid store domain: {domain}")
        st["domain"] = cleaned
    if competitors is not None:
        clean_list = []
        for c in competitors:
            dom = _clean_domain(c)
            if dom and dom not in clean_list:
                clean_list.append(dom)
        st["competitors"] = clean_list[:10]
    _save(root, state)
    return get_state(root)


def research_keywords(
    root: Path,
    seeds: list[str],
    *,
    limit: int = 40,
    mode: str = "auto",
    fetcher: Fetcher | None = None,
) -> dict[str, Any]:
    """Run D2C commercial keyword research via DataForSEO BYOK or zero-cost store/GSC seed mining."""
    state = _load(root)
    clean_seeds = [re.sub(r"\s+", " ", str(s or "")).strip().lower() for s in seeds if str(s or "").strip()]
    auth_header, _ = _dataforseo_auth(root)

    if mode == "free" or (not auth_header and not clean_seeds):
        mined = _mine_zero_cost_seeds(root)
        state["keywords"] = mined
        _save(root, state)
        out = get_state(root)
        out["run_note"] = f"Mined {len(mined)} commercial keywords at $0.00 from your store, Search Console, and Google Ads."
        return out

    if not clean_seeds:
        raise ValueError("Enter at least one seed product or category keyword (e.g., gold mangalsutra, vitamin c serum).")

    if not auth_header:
        # Still provide immediate structured D2C intent ideas from seeds + store signals without fabricating volumes
        mined = _mine_zero_cost_seeds(root)
        by_kw = {r["keyword"]: r for r in mined}
        for seed in clean_seeds:
            if seed not in by_kw:
                intent, page_type = classify_d2c_intent(seed)
                by_kw[seed] = {
                    "keyword": seed,
                    "volume": 0,
                    "cpc": 0.0,
                    "kd": None,
                    "intent": intent,
                    "page_type": page_type,
                    "opportunity": score_d2c_opportunity(200, 0.8, 30, intent),
                    "source": "seed_unmeasured",
                    "organic_rank": None,
                    "paid_spend": 0.0,
                }
        merged = sorted(by_kw.values(), key=lambda r: (r["opportunity"], r["volume"]), reverse=True)[:MAX_SAVED_KEYWORDS]
        state["keywords"] = merged
        _save(root, state)
        out = get_state(root)
        out["run_note"] = (
            "Saved seed keywords with D2C intent classification ($0.00). "
            "Add DATAFORSEO_API_KEY in Settings -> Control Plane to pull live search volume, CPC, and difficulty."
        )
        return out

    est = ESTIMATED_CALL_COST_USD["keyword_ideas"]
    _check_budget(state, est)
    fn = fetcher or _default_fetcher
    loc = int(state["settings"].get("location_code") or DEFAULT_LOCATION)
    lang = str(state["settings"].get("language_code") or DEFAULT_LANGUAGE)
    payload = {
        "keywords": clean_seeds[:10],
        "location_code": loc,
        "language_code": lang,
        "include_seed_keyword": True,
        "limit": max(10, min(100, int(limit))),
    }
    resp = fn("dataforseo_labs/google/keyword_ideas/live", payload, auth_header)
    actual_cost = float(resp.get("cost") or est)
    _record_spend(state, "keyword_ideas", actual_cost)

    gsc = _read_gsc_queries(root)
    paid = {p["keyword"]: p["paid_spend"] for p in _read_duckdb_paid_terms(root)}
    existing = {r["keyword"]: r for r in (state.get("keywords") or []) if isinstance(r, dict) and r.get("keyword")}

    tasks = resp.get("tasks") or []
    added = 0
    for task in tasks:
        for res in task.get("result") or []:
            for item in res.get("items") or []:
                kw = str(item.get("keyword") or "").strip().lower()
                if not kw:
                    continue
                ki = item.get("keyword_info") or {}
                kp = item.get("keyword_properties") or {}
                vol = int(ki.get("search_volume") or 0)
                cpc = round(float(ki.get("cpc") or 0.0), 2)
                kd = kp.get("keyword_difficulty")
                kd_val = int(kd) if kd is not None else None
                intent, page_type = classify_d2c_intent(kw)
                g = gsc.get(kw)
                existing[kw] = {
                    "keyword": kw,
                    "volume": vol,
                    "cpc": cpc,
                    "kd": kd_val,
                    "intent": intent,
                    "page_type": page_type,
                    "opportunity": score_d2c_opportunity(vol, cpc, kd_val if kd_val is not None else 35, intent),
                    "source": "dataforseo",
                    "organic_rank": g["position"] if g else None,
                    "paid_spend": paid.get(kw, 0.0),
                }
                added += 1

    merged = sorted(existing.values(), key=lambda r: (r["opportunity"], r["volume"]), reverse=True)[:MAX_SAVED_KEYWORDS]
    state["keywords"] = merged
    _save(root, state)
    out = get_state(root)
    out["run_note"] = f"Pulled {added} commercial D2C keywords via DataForSEO (${actual_cost:.3f} used)."
    return out


def spy_competitor(
    root: Path,
    competitor_domain: str,
    *,
    limit: int = 50,
    fetcher: Fetcher | None = None,
) -> dict[str, Any]:
    """Inspect a D2C competitor's top organic ranking collections & products and highlight gaps."""
    dom = _clean_domain(competitor_domain)
    if not dom:
        raise ValueError(f"Enter a valid competitor domain (e.g., competitor.com). Got: {competitor_domain}")

    state = _load(root)
    auth_header, _ = _dataforseo_auth(root)
    if not auth_header:
        raise ValueError(
            "DATAFORSEO_API_KEY (or DATAFORSEO_LOGIN + DATAFORSEO_PASSWORD) is required for live Competitor Spy. "
            "Add it in Settings -> Control Plane (typical cost: ~$0.06 per competitor scan)."
        )

    est = ESTIMATED_CALL_COST_USD["competitor_spy"]
    _check_budget(state, est)
    fn = fetcher or _default_fetcher
    loc = int(state["settings"].get("location_code") or DEFAULT_LOCATION)
    lang = str(state["settings"].get("language_code") or DEFAULT_LANGUAGE)
    payload = {
        "target": dom,
        "location_code": loc,
        "language_code": lang,
        "limit": max(10, min(100, int(limit))),
        "order_by": ["ranked_serp_element.serp_item.etv,desc"],
    }
    resp = fn("dataforseo_labs/google/ranked_keywords/live", payload, auth_header)
    actual_cost = float(resp.get("cost") or est)
    _record_spend(state, f"competitor_spy:{dom}", actual_cost)

    gsc = _read_gsc_queries(root)
    tracked_ranks = {t["keyword"]: t.get("rank") for t in (state.get("tracked") or []) if isinstance(t, dict)}
    gaps: list[dict[str, Any]] = []
    kind_counts = {"collection": 0, "product": 0, "blog": 0, "home": 0, "page": 0}
    total_etv = 0.0

    for task in resp.get("tasks") or []:
        for res in task.get("result") or []:
            for item in res.get("items") or []:
                kd_data = item.get("keyword_data") or {}
                kw = str(kd_data.get("keyword") or "").strip().lower()
                if not kw:
                    continue
                ki = kd_data.get("keyword_info") or {}
                kp = kd_data.get("keyword_properties") or {}
                serp = (item.get("ranked_serp_element") or {}).get("serp_item") or {}
                url = str(serp.get("url") or "")
                comp_rank = int(serp.get("rank_group") or serp.get("rank_absolute") or 0)
                etv = round(float(serp.get("etv") or 0.0), 1)
                vol = int(ki.get("search_volume") or 0)
                cpc = round(float(ki.get("cpc") or 0.0), 2)
                kd_val = kp.get("keyword_difficulty")
                url_kind = classify_url_kind(url)
                kind_counts[url_kind] = kind_counts.get(url_kind, 0) + 1
                total_etv += etv
                intent, page_type = classify_d2c_intent(kw, url)
                our_rank = tracked_ranks.get(kw)
                if our_rank is None and kw in gsc:
                    our_rank = gsc[kw].get("position")
                is_gap = comp_rank > 0 and comp_rank <= 10 and (our_rank is None or float(our_rank) > 15)
                gaps.append({
                    "competitor": dom,
                    "keyword": kw,
                    "comp_rank": comp_rank,
                    "our_rank": our_rank,
                    "is_gap": is_gap,
                    "volume": vol,
                    "cpc": cpc,
                    "kd": int(kd_val) if kd_val is not None else None,
                    "etv": etv,
                    "url": url,
                    "url_kind": url_kind,
                    "intent": intent,
                    "page_type": page_type,
                    "opportunity": score_d2c_opportunity(vol, cpc, kd_val if kd_val is not None else 35, intent),
                })

    gaps.sort(key=lambda r: (1 if r["is_gap"] else 0, r["opportunity"], r["etv"]), reverse=True)
    # Keep latest rows for this competitor + previous competitors up to limit
    other = [g for g in (state.get("competitor_gaps") or []) if g.get("competitor") != dom]
    state["competitor_gaps"] = (gaps + other)[:MAX_COMPETITOR_ROWS]
    comps = list(state["settings"].get("competitors") or [])
    if dom not in comps:
        comps.append(dom)
        state["settings"]["competitors"] = comps[:10]
    summary = dict(state.get("competitor_summary") or {})
    summary[dom] = {
        "domain": dom,
        "scanned_at": _now_iso(),
        "keywords_found": len(gaps),
        "gap_count": sum(1 for g in gaps if g["is_gap"]),
        "est_traffic": round(total_etv, 1),
        "kinds": kind_counts,
    }
    state["competitor_summary"] = summary
    _save(root, state)
    out = get_state(root)
    out["run_note"] = f"Scanned {dom}: found {len(gaps)} ranking terms ({summary[dom]['gap_count']} top-10 gaps, ${actual_cost:.3f})."
    return out


def manage_tracked(
    root: Path,
    *,
    action: str,
    keywords: list[str] | None = None,
    target_url: str = "",
    fetcher: Fetcher | None = None,
) -> dict[str, Any]:
    """Add, remove, or refresh money-keyword organic ranks (Top 25-50 collections & hero SKUs)."""
    state = _load(root)
    tracked = list(state.get("tracked") or [])
    by_kw = {str(t.get("keyword") or "").lower(): t for t in tracked if isinstance(t, dict) and t.get("keyword")}

    if action == "add":
        gsc = _read_gsc_queries(root)
        added = 0
        for raw in keywords or []:
            kw = re.sub(r"\s+", " ", str(raw or "")).strip().lower()
            if not kw or kw in by_kw or len(by_kw) >= MAX_TRACKED_KEYWORDS:
                continue
            intent, page_type = classify_d2c_intent(kw, target_url)
            g = gsc.get(kw)
            by_kw[kw] = {
                "keyword": kw,
                "intent": intent,
                "page_type": page_type,
                "target_url": str(target_url or "").strip(),
                "rank": g["position"] if g else None,
                "prev_rank": None,
                "delta": None,
                "ranking_url": g.get("url", "") if g else "",
                "checked_at": _now_iso() if g else "",
                "source": "gsc" if g else "manual",
            }
            added += 1
        state["tracked"] = list(by_kw.values())
        _save(root, state)
        out = get_state(root)
        out["run_note"] = f"Added {added} money keyword(s) to rank tracker."
        return out

    if action == "remove":
        drop = {str(k or "").strip().lower() for k in (keywords or [])}
        state["tracked"] = [t for kw, t in by_kw.items() if kw not in drop]
        _save(root, state)
        out = get_state(root)
        out["run_note"] = "Removed selected keyword(s) from rank tracker."
        return out

    if action == "refresh":
        if not by_kw:
            raise ValueError("Add at least one money keyword before refreshing ranks.")
        domain = _clean_domain(str(state["settings"].get("domain") or _brand_meta(root)["domain"] or ""))
        auth_header, _ = _dataforseo_auth(root)
        gsc = _read_gsc_queries(root)
        if not auth_header:
            updated = 0
            for kw, rec in by_kw.items():
                g = gsc.get(kw)
                if g and g.get("position") is not None:
                    prev = rec.get("rank")
                    new_r = g["position"]
                    rec["prev_rank"] = prev
                    rec["rank"] = new_r
                    rec["delta"] = round(float(prev) - float(new_r), 1) if prev is not None else 0.0
                    rec["ranking_url"] = g.get("url") or rec.get("ranking_url") or ""
                    rec["checked_at"] = _now_iso()
                    rec["source"] = "gsc"
                    updated += 1
            state["tracked"] = list(by_kw.values())
            _save(root, state)
            out = get_state(root)
            out["run_note"] = (
                f"Refreshed {updated} rank(s) from Google Search Console ($0.00). "
                "Add DATAFORSEO_API_KEY to check live Google SERP positions for every tracked keyword."
            )
            return out

        if not domain:
            raise ValueError("Set your store domain in SEO Research settings before running live SERP rank checks.")
        kw_list = list(by_kw.keys())[:50]
        est = round(len(kw_list) * ESTIMATED_CALL_COST_USD["rank_check"], 4)
        _check_budget(state, est)
        fn = fetcher or _default_fetcher
        loc = int(state["settings"].get("location_code") or DEFAULT_LOCATION)
        lang = str(state["settings"].get("language_code") or DEFAULT_LANGUAGE)
        total_cost = 0.0
        for kw in kw_list:
            resp = fn(
                "serp/google/organic/live/regular",
                {"keyword": kw, "location_code": loc, "language_code": lang, "depth": 30},
                auth_header,
            )
            total_cost += float(resp.get("cost") or ESTIMATED_CALL_COST_USD["rank_check"])
            found_rank = None
            found_url = ""
            for task in resp.get("tasks") or []:
                for res in task.get("result") or []:
                    for item in res.get("items") or []:
                        if item.get("type") != "organic":
                            continue
                        item_dom = _clean_domain(str(item.get("domain") or item.get("url") or ""))
                        if item_dom == domain or item_dom.endswith("." + domain):
                            found_rank = int(item.get("rank_group") or item.get("rank_absolute") or 0) or None
                            found_url = str(item.get("url") or "")
                            break
                    if found_rank is not None:
                        break
            rec = by_kw[kw]
            prev = rec.get("rank")
            rec["prev_rank"] = prev
            rec["rank"] = found_rank
            rec["delta"] = (
                round(float(prev) - float(found_rank), 1)
                if prev is not None and found_rank is not None
                else None
            )
            rec["ranking_url"] = found_url
            rec["checked_at"] = _now_iso()
            rec["source"] = "dataforseo"

        _record_spend(state, f"rank_check:{len(kw_list)}", total_cost)
        state["tracked"] = list(by_kw.values())
        _save(root, state)
        out = get_state(root)
        out["run_note"] = f"Checked live Google ranks for {len(kw_list)} money keywords (${total_cost:.3f})."
        return out

    raise ValueError(f"Unsupported rank tracker action: {action}")


def analyze_paid_organic_overlap(root: Path) -> dict[str, Any]:
    """Cross-check DuckDB Google Ads spend against GSC & tracked organic ranks ($0.00 LLM/API cost)."""
    state = _load(root)
    paid_terms = _read_duckdb_paid_terms(root)
    gsc = _read_gsc_queries(root)
    organic: dict[str, dict[str, Any]] = dict(gsc)
    for rec in state.get("tracked") or []:
        kw = str(rec.get("keyword") or "").lower()
        if kw and rec.get("rank") is not None:
            organic[kw] = {
                "query": kw,
                "position": float(rec["rank"]),
                "clicks": organic.get(kw, {}).get("clicks", 0),
                "impressions": organic.get(kw, {}).get("impressions", 0),
                "url": rec.get("ranking_url") or organic.get(kw, {}).get("url", ""),
            }

    cannibalization: list[dict[str, Any]] = []
    missing_organic: list[dict[str, Any]] = []
    total_savings = 0.0

    for item in paid_terms:
        kw = item["keyword"]
        spend = float(item["paid_spend"] or 0.0)
        conv = float(item["paid_conversions"] or 0.0)
        org = organic.get(kw)
        pos = org.get("position") if org else None
        if pos is not None and pos <= 3.0 and spend > 0:
            est_save = round(spend * 0.35, 2)
            total_savings += est_save
            cannibalization.append({
                "keyword": kw,
                "organic_rank": pos,
                "paid_spend": spend,
                "paid_clicks": item["paid_clicks"],
                "paid_conversions": conv,
                "est_savings": est_save,
                "organic_url": org.get("url", "") if org else "",
                "recommendation": "Test reducing exact-match bid by 30-40% while organic holds top 3.",
            })
        elif (pos is None or pos > 15.0) and (conv >= 1.0 or spend > 0):
            intent, page_type = classify_d2c_intent(kw)
            missing_organic.append({
                "keyword": kw,
                "organic_rank": pos,
                "paid_spend": spend,
                "paid_conversions": conv,
                "page_type": page_type,
                "intent": intent,
                "recommendation": f"Build a dedicated {page_type.lower()} to capture free clicks for this proven buyer term.",
            })

    cannibalization.sort(key=lambda r: r["est_savings"], reverse=True)
    missing_organic.sort(key=lambda r: (r["paid_conversions"], r["paid_spend"]), reverse=True)
    state["overlap"] = {
        "updated_at": _now_iso(),
        "cannibalization": cannibalization[:40],
        "missing_organic": missing_organic[:40],
        "est_monthly_savings": round(total_savings, 2),
        "paid_terms_checked": len(paid_terms),
        "organic_terms_checked": len(organic),
    }
    _save(root, state)
    out = get_state(root)
    out["run_note"] = (
        f"Checked {len(paid_terms)} paid search terms against {len(organic)} organic terms ($0.00): "
        f"{len(cannibalization)} cannibalization alerts and {len(missing_organic)} organic gaps."
    )
    return out
