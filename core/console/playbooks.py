"""Living Brand Playbooks & Ad Copy RAG Repository for Playbook-Driven Autonomous Launch (PRD-playbook-launch-v4.md).

Stored per brand under clients/<brand>/playbooks/ (gitignored):
  config.json            source URLs (master ad copy Google Doc, website), primary metric (roas|poas|gp_per_order), refresh cadence
  ad_copy_doc.md         local export of the brand's master ad copy Google Doc (via gdrive CLI or public link)
  ad_copy_repo.json      scraped ad copies (last 60d + all-time winners/losers) enriched with visual archetype & audience tags
  website_context.json   live promos, offers, categories & trust signals scraped from the brand's website
  <playbook_id>.md       10 living, editable playbooks:
                           ad_copy, creative_archetypes, creative_formats, campaign_structure,
                           audiences, demographics, placements, enhancements, learnings, live_context

Routes:
  GET  /api/desk/playbooks                all playbooks, config, staleness, repo summary & top copies
  POST /api/desk/playbooks/config         update ad_copy_doc_url / website_url / primary_metric / auto_refresh_days
  POST /api/desk/playbooks/refresh        re-scrape doc + warehouse copies + website and regenerate playbooks
  POST /api/desk/playbooks/save           save owner edits to a playbook's markdown
  GET  /api/desk/playbooks/search         TF-IDF similarity search over ad copy repo + doc chunks
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from core.console import api, launch
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

PLAYBOOK_META = [
    ("ad_copy", "Ad Copy", "Voice, hooks, formatting, length, power phrases, trust bullets & active promo framing"),
    ("creative_archetypes", "Creative Visuals", "Model face vs product-only vs founder/UGC vs review static: what worked, what flopped & best paired copy"),
    ("creative_formats", "Formats & Ratios", "Video vs Static vs Carousel, video length buckets & 9:16 vs 4:5/1:1 ad set grouping"),
    ("campaign_structure", "ABO vs CBO & Budgets", "CBO vs ABO performance, launch daily budgets, scaling caps, margin & gross profit/order targets"),
    ("optimization_goal", "Value vs Conversions", "Maximise value of conversions (VALUE) vs Maximise number of conversions (OFFSITE_CONVERSIONS) by audience, creative format & funnel stage"),
    ("launch_placement", "Existing vs New Campaign", "When to add new creatives into a running campaign vs launch a fresh campaign: spend starvation & pre/post ROAS uplift"),
    ("audiences", "Audiences & Funnel", "Broad, Lookalike, Interest & Retargeting ROAS, Advantage+ Audience ON/OFF & buyer exclusions"),
    ("demographics", "Demographics", "Age × gender winners vs spend bleeders and top vs worst regions from account data"),
    ("placements", "Placements", "Winning vs bleeding placements per format and permanent placement exclusions"),
    ("enhancements", "Enhancements", "Empirical Enhancements ON vs OFF ROAS proof + all 22 Meta Advantage+ Creative & translation toggles locked OFF"),
    ("learnings", "What Worked vs Didn't", "Top winning ads vs biggest spend bleeders, anti-patterns to avoid & past launch results"),
    ("live_context", "Live Website & Offers", "Live website promos, trust signals, sales calendar & category gross margins"),
]
PLAYBOOK_IDS = {k for k, _, _ in PLAYBOOK_META}
PLAYBOOK_ALIASES = {"budgets_structure": "campaign_structure"}
VALID_METRICS = ("roas", "poas", "gp_per_order")

GDOC_RE = re.compile(r"docs\.google\.com/document/d/([A-Za-z0-9_-]{10,})")
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "our", "are", "was", "were", "have", "has",
    "not", "but", "all", "can", "will", "just", "more", "out", "about", "into", "over", "than", "then", "also",
    "get", "now", "shop", "here", "make", "made", "every", "very", "its", "their", "they", "them", "what", "when",
}


def _dir(root: Path) -> Path:
    p = Path(root) / "playbooks"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _read_json(p: Path, default):
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return default


def _write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


# ------------------------------------------------------------------ config

def load_config(root: Path) -> dict:
    p = _dir(root) / "config.json"
    cfg = _read_json(p, {})
    if not isinstance(cfg, dict):
        cfg = {}
    default_url = ""
    try:
        d = launch.defaults(root)
        default_url = str((d.get("ad") or {}).get("link_url") or "")
    except Exception:  # noqa: BLE001
        pass
    def _opt_int(v, default, lo=0, hi=10_000_000):
        if v is None or v == "":
            return default
        try:
            return max(lo, min(hi, int(float(v))))
        except (TypeError, ValueError):
            return default

    lm = str(cfg.get("lookback_mode") or "all_time")
    if lm not in ("all_time", "24m", "12m"):
        lm = "all_time"
    out = {
        "ad_copy_doc_url": str(cfg.get("ad_copy_doc_url") or ""),
        "website_url": str(cfg.get("website_url") or default_url),
        "primary_metric": str(cfg.get("primary_metric") or "roas") if cfg.get("primary_metric") in VALID_METRICS else "roas",
        "auto_refresh_days": _opt_int(cfg.get("auto_refresh_days"), 7, 1, 90),
        "lookback_mode": lm,
        "min_spend": _opt_int(cfg.get("min_spend"), 5000, 0, 5_000_000),
        "max_spend": _opt_int(cfg.get("max_spend"), None, 500, 50_000_000) if cfg.get("max_spend") not in (None, "", 0) else None,
        "analysis_min_spend": _opt_int(cfg.get("analysis_min_spend"), 10000, 0, 5_000_000),
        "require_purchase": bool(cfg.get("require_purchase", True)),
        "ad_copy_limit": _opt_int(cfg.get("ad_copy_limit"), 300, 50, 2000),
        "last_refreshed_at": cfg.get("last_refreshed_at"),
        "doc_synced_at": cfg.get("doc_synced_at"),
        "website_synced_at": cfg.get("website_synced_at"),
        "edited": dict(cfg.get("edited") or {}),
    }
    return out


def save_config(root: Path, patch: dict) -> dict:
    cur = load_config(root)
    for k in ("ad_copy_doc_url", "website_url", "primary_metric", "auto_refresh_days", "lookback_mode",
              "min_spend", "analysis_min_spend", "require_purchase", "ad_copy_limit",
              "last_refreshed_at", "doc_synced_at", "website_synced_at"):
        if k in patch and patch[k] is not None:
            cur[k] = patch[k]
    if "max_spend" in patch:
        v = patch["max_spend"]
        if v in (None, "", 0, "0"):
            cur["max_spend"] = None
        else:
            try:
                cur["max_spend"] = max(500, min(50_000_000, int(float(v))))
            except (TypeError, ValueError):
                cur["max_spend"] = None
    if cur["primary_metric"] not in VALID_METRICS:
        cur["primary_metric"] = "roas"
    if cur["lookback_mode"] not in ("all_time", "24m", "12m"):
        cur["lookback_mode"] = "all_time"
    for k, lo, hi, df in (("auto_refresh_days", 1, 90, 7), ("min_spend", 0, 5_000_000, 5000),
                          ("analysis_min_spend", 0, 5_000_000, 10000), ("ad_copy_limit", 50, 2000, 300)):
        try:
            cur[k] = max(lo, min(hi, int(float(cur[k]))))
        except (TypeError, ValueError):
            cur[k] = df
    cur["require_purchase"] = bool(cur.get("require_purchase", True))
    if "edited" in patch and isinstance(patch["edited"], dict):
        cur["edited"] = patch["edited"]
    _write_json(_dir(root) / "config.json", cur)
    return cur


# ------------------------------------------------------------------ 1. Google Doc Ad Copy Exporter

def _find_gdrive() -> str | None:
    return shutil.which("gdrive")


def sync_ad_copy_doc(root: Path, url: str | None = None) -> dict:
    """Download the brand's master ad copy Google Doc into playbooks/ad_copy_doc.md."""
    cfg = load_config(root)
    doc_url = str(url if url is not None else cfg.get("ad_copy_doc_url") or "").strip()
    if not doc_url:
        p = _dir(root) / "ad_copy_doc.md"
        return {"ok": p.exists(), "bytes": p.stat().st_size if p.exists() else 0, "source": "local" if p.exists() else "none"}
    m = GDOC_RE.search(doc_url)
    if not m:
        raise ValueError("Paste a valid Google Docs link (https://docs.google.com/document/d/...).")
    doc_id = m.group(1)
    dst = _dir(root) / "ad_copy_doc.md"

    # 1. Try connected gdrive CLI (`gdrive readonly export <id> <dst> --format md`)
    gbin = _find_gdrive()
    if gbin:
        try:
            p = subprocess.run([gbin, "readonly", "export", doc_id, str(dst), "--format", "md"],
                               capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
            if p.returncode == 0 and dst.exists() and dst.stat().st_size > 20:
                save_config(root, {"ad_copy_doc_url": doc_url, "doc_synced_at": datetime.now().isoformat(timespec="seconds")})
                return {"ok": True, "bytes": dst.stat().st_size, "source": "gdrive", "doc_id": doc_id}
        except Exception:  # noqa: BLE001
            pass

    # 2. Fallback: public export link
    pub_url = f"https://docs.google.com/document/d/{urllib.parse.quote(doc_id)}/export?format=txt"
    try:
        req = urllib.request.Request(pub_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "text/plain" in ctype:
                txt = r.read().decode("utf-8", "replace").strip()
                if txt:
                    dst.write_text(txt, encoding="utf-8")
                    save_config(root, {"ad_copy_doc_url": doc_url, "doc_synced_at": datetime.now().isoformat(timespec="seconds")})
                    return {"ok": True, "bytes": len(txt), "source": "public_link", "doc_id": doc_id}
    except Exception:  # noqa: BLE001
        pass

    if dst.exists() and dst.stat().st_size > 20:
        return {"ok": True, "bytes": dst.stat().st_size, "source": "cached_local", "doc_id": doc_id}
    return {"ok": False, "bytes": 0, "error": "Could not read that Google Doc. Share it with your connected Google account or set link sharing to view."}


# ------------------------------------------------------------------ 2. Warehouse Ad Copy Scraper (last 60d + all-time winners)

def scrape_ad_copy_repo(root: Path, days_recent: int = 60, cfg: dict | None = None) -> dict:
    """Pull top spending ad copies from DuckDB honoring brand playbook filters (min_spend, max_spend, require_purchase, ad_copy_limit, lookback_mode)."""
    root = Path(root)
    cfg = cfg or load_config(root)
    min_sp = max(500, int(cfg.get("min_spend") or 5000))
    max_sp = cfg.get("max_spend")
    req_purch = bool(cfg.get("require_purchase", True))
    limit_n = max(50, min(2000, int(cfg.get("ad_copy_limit") or 300)))
    lm = str(cfg.get("lookback_mode") or "all_time")
    date_where = (
        "" if lm == "all_time" else
        f"AND TRY_CAST(m.date AS DATE) >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL {730 if lm == '24m' else 365} DAY FROM main.meta_daily_insights)"
    )
    having_parts = [f"SUM(TRY_CAST(m.spend AS DOUBLE)) >= {min_sp}"]
    if max_sp:
        having_parts.append(f"SUM(TRY_CAST(m.spend AS DOUBLE)) <= {int(max_sp)}")
    if req_purch:
        having_parts.append("SUM(TRY_CAST(m.purchases AS DOUBLE)) >= 1")
    having_sql = " AND ".join(having_parts)

    items: list[dict] = []
    recent_cutoff = (date.today() - timedelta(days=days_recent)).isoformat()
    try:
        con = api._ro(root)  # noqa: SLF001
        try:
            existing_tbls = {
                r[0] for r in con.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
                ).fetchall()
            }
            has_el = "ad_elements" in existing_tbls
            has_aud = "adset_audiences" in existing_tbls
            el_sel = (
                ", any_value(e.el_first_frame_face_visible) AS face_visible"
                ", any_value(e.el_talent) AS talent"
                ", any_value(e.el_v2_shot_type) AS shot_type"
                ", any_value(e.el_hook_type) AS hook_type"
                ", any_value(e.el_angle) AS angle"
                ", any_value(e.el_v2_shoot_style) AS shoot_style"
                ", any_value(e.el_product_category) AS product_category"
                ", any_value(e.el_v2_body_area) AS body_area"
                ", any_value(e.el_length_bucket) AS length_bucket"
                if has_el else ""
            )
            aud_sel = (
                ", any_value(a.audience_type) AS audience_type"
                ", any_value(a.funnel_stage) AS funnel_stage"
                ", any_value(a.budget_level) AS budget_level"
                if has_aud else ""
            )
            el_join = "LEFT JOIN main.ad_elements e ON e.ad_id = c.ad_id" if has_el else ""
            aud_join = "LEFT JOIN main.adset_audiences a ON a.adset_id = c.adset_id" if has_aud else ""
            df = con.execute(f"""
                SELECT c.ad_id, c.ad_name, c.campaign_name, c.format,
                       c.primary_text, c.headline, c.description, c.cta, c.video_lengths_s,
                       SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                       SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS revenue,
                       SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purchases,
                       SUM(TRY_CAST(m.link_clicks AS DOUBLE)) AS clicks,
                       SUM(TRY_CAST(m.impressions AS DOUBLE)) AS impressions,
                       MIN(m.date) AS first_date,
                       MAX(m.date) AS last_date
                       {el_sel}
                       {aud_sel}
                FROM main.meta_creatives c
                JOIN main.meta_daily_insights m ON m.entity_id = c.ad_id AND m.level = 'ad'
                {el_join}
                {aud_join}
                WHERE c.primary_text IS NOT NULL AND length(trim(c.primary_text)) >= 15
                  {date_where}
                GROUP BY c.ad_id, c.ad_name, c.campaign_name, c.format,
                         c.primary_text, c.headline, c.description, c.cta, c.video_lengths_s
                HAVING {having_sql}
                ORDER BY spend DESC
                LIMIT {limit_n}
            """).df()
        finally:
            con.close()
        for r in df.to_dict("records"):
            sp = float(r.get("spend") or 0)
            rv = float(r.get("revenue") or 0)
            pu = float(r.get("purchases") or 0)
            im = float(r.get("impressions") or 0)
            cl = float(r.get("clicks") or 0)
            last_d = str(r.get("last_date") or "")[:10]
            def _clean_s(v, cap: int) -> str:
                s = "" if (v is None or (isinstance(v, float) and v != v)) else str(v).strip()
                return "" if s.lower() in ("nan", "none", "null") else s[:cap]
            fv = r.get("face_visible")
            face_vis = bool(fv) if isinstance(fv, bool) else (str(fv).lower() == "true" if fv is not None and str(fv).lower() in ("true", "false") else None)
            items.append({
                "ad_id": str(r.get("ad_id") or ""),
                "ad_name": _clean_s(r.get("ad_name"), 120),
                "campaign_name": _clean_s(r.get("campaign_name"), 120),
                "format": _clean_s(r.get("format"), 40) or "unknown",
                "primary_text": _clean_s(r.get("primary_text"), 1200),
                "headline": _clean_s(r.get("headline"), 160),
                "description": _clean_s(r.get("description"), 160),
                "cta": _clean_s(r.get("cta"), 40) or "SHOP_NOW",
                "spend": round(sp, 0),
                "revenue": round(rv, 0),
                "purchases": round(pu, 0),
                "roas": round(rv / sp, 2) if sp > 0 else 0.0,
                "ctr": round(cl * 100 / im, 2) if im > 0 else 0.0,
                "first_date": str(r.get("first_date") or "")[:10],
                "last_date": last_d,
                "recent_60d": bool(last_d and last_d >= recent_cutoff),
                "face_visible": face_vis,
                "talent": _clean_s(r.get("talent"), 40),
                "shot_type": _clean_s(r.get("shot_type"), 40),
                "hook_type": _clean_s(r.get("hook_type"), 40),
                "angle": _clean_s(r.get("angle"), 40),
                "shoot_style": _clean_s(r.get("shoot_style"), 40),
                "product_category": _clean_s(r.get("product_category"), 40),
                "body_area": _clean_s(r.get("body_area"), 40),
                "length_bucket": _clean_s(r.get("length_bucket"), 24),
                "audience_type": _clean_s(r.get("audience_type"), 40),
                "funnel_stage": _clean_s(r.get("funnel_stage"), 24),
                "budget_level": _clean_s(r.get("budget_level"), 32),
            })
    except Exception:  # noqa: BLE001
        pass

    payload = {
        "scraped_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(items),
        "recent_60d_count": sum(1 for x in items if x.get("recent_60d")),
        "items": items,
    }
    _write_json(_dir(root) / "ad_copy_repo.json", payload)
    return payload


# ------------------------------------------------------------------ 3. Live Website Context, Site Map & UTM Indexer

DEFAULT_UTM_TEMPLATE = "utm_source=Meta&utm_medium=Ads&utm_campaign={{campaign.name}}&utm_content={{ad.name}}"


def _norm_base_url(u: str) -> str:
    s = str(u or "").strip()
    if "|||" in s:
        s = s.split("|||", 1)[0].strip()
    if not re.match(r"^https?://", s, re.I):
        return ""
    p = urllib.parse.urlsplit(s)
    scheme = "https"
    host = p.netloc.lower()
    path = re.sub(r"/+", "/", p.path or "/").rstrip("/") or "/"
    return f"{scheme}://{host}{'' if path == '/' else path}"


def _url_slug_title(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    segs = [s for s in (p.path or "").split("/") if s and s.lower() not in ("m", "collections", "collection", "category", "product-category", "shop", "pages", "products", "en")]
    if not segs:
        return "Homepage"
    return re.sub(r"[-_]+", " ", urllib.parse.unquote(segs[-1])).strip().title()[:60]


def _extract_warehouse_urls_and_utm(root: Path, site_host: str = "") -> tuple[list[dict], str]:
    """Pull historical destination URLs (with spend & ROAS) and detect the brand's real Meta UTM convention."""
    pages: dict[str, dict] = {}
    utm_counts: Counter = Counter()
    try:
        con = api._ro(root)  # noqa: SLF001
        try:
            rows = con.execute("""
                SELECT c.destination_url,
                       COUNT(DISTINCT c.ad_id) AS n_ads,
                       SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                       SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev
                FROM main.meta_creatives c
                JOIN main.meta_daily_insights m ON m.entity_id = c.ad_id AND m.level = 'ad'
                WHERE c.destination_url IS NOT NULL AND length(trim(c.destination_url)) > 8
                GROUP BY 1
                HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 1000
                ORDER BY spend DESC LIMIT 120
            """).fetchall()
            for raw_u, n_ads, sp, rv in rows:
                s = str(raw_u or "").split("|||", 1)[0].strip()
                base = _norm_base_url(s)
                if not base:
                    continue
                if site_host and urllib.parse.urlsplit(base).netloc.lower().lstrip("www.") != site_host.lstrip("www."):
                    continue
                q = urllib.parse.urlsplit(s).query
                if q and "utm_source=" in q.lower():
                    utm_counts[q] += max(1, int(_num(n_ads)))
                cur = pages.get(base)
                spf, rvf = _num(sp), _num(rv)
                if cur:
                    cur["spend"] += spf
                    cur["rev"] += rvf
                    cur["n_ads"] += int(_num(n_ads))
                else:
                    pages[base] = {
                        "url": base, "title": _url_slug_title(base), "source": "historical_ad",
                        "spend": spf, "rev": rvf, "n_ads": int(_num(n_ads)),
                    }
            # Also inspect raw.meta_creatives.url_tags if present
            try:
                tag_rows = con.execute("""
                    SELECT url_tags, COUNT(*) AS cnt
                    FROM raw.meta_creatives
                    WHERE url_tags IS NOT NULL AND lower(url_tags) LIKE '%utm_source=%'
                    GROUP BY 1 ORDER BY 2 DESC LIMIT 10
                """).fetchall()
                for ut, cnt in tag_rows:
                    u_clean = str(ut or "").strip().lstrip("?&")
                    if u_clean:
                        utm_counts[u_clean] += int(_num(cnt))
            except Exception:  # noqa: BLE001
                pass
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass

    out_pages = []
    for pg in pages.values():
        sp, rv = pg["spend"], pg["rev"]
        out_pages.append({
            "url": pg["url"],
            "title": pg["title"],
            "source": pg["source"],
            "spend": round(sp, 0),
            "roas": round(rv / sp, 2) if sp > 0 else 0.0,
            "n_ads": pg["n_ads"],
        })
    out_pages.sort(key=lambda x: -x["spend"])

    # Prefer a UTM template containing dynamic {{campaign.name}} macro if the brand uses one
    utm_tpl = DEFAULT_UTM_TEMPLATE
    if utm_counts:
        ranked = sorted(utm_counts.items(), key=lambda kv: (1 if "{{" in kv[0] else 0, kv[1]), reverse=True)
        utm_tpl = ranked[0][0]
    return out_pages[:50], utm_tpl


def _crawl_site_pages(site_url: str, html: str) -> list[dict]:
    """Extract live collection/category/sale pages from homepage navigation links + sitemap.xml (fast, bounded)."""
    p = urllib.parse.urlsplit(site_url)
    origin = f"https://{p.netloc.lower()}"
    host_bare = p.netloc.lower().lstrip("www.")
    found: dict[str, dict] = {}
    skip_pat = re.compile(
        r"/(cart|checkout|account|login|register|signup|wishlist|search|privacy|terms|policy|refund|shipping|contact|about|faq|blog|cdn-cgi|wp-content|static|assets)\b|\.(?:jpg|jpeg|png|webp|svg|pdf|css|js|xml|ico)$",
        re.I,
    )

    # 1. Homepage navigation & collection links
    for m in re.finditer(r'<a[^>]+href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
        href, raw_lbl = m.group(1).strip(), m.group(2)
        if not href or href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        full = urllib.parse.urljoin(origin + "/", href)
        base = _norm_base_url(full)
        if not base or urllib.parse.urlsplit(base).netloc.lower().lstrip("www.") != host_bare:
            continue
        path = urllib.parse.urlsplit(base).path
        if not path or path == "/" or skip_pat.search(path):
            continue
        lbl = re.sub(r"<[^>]+>", " ", raw_lbl)
        lbl = re.sub(r"\s+", " ", lbl).strip()
        if not lbl or len(lbl) > 65:
            lbl = _url_slug_title(base)
        if base not in found:
            found[base] = {"url": base, "title": lbl[:60], "source": "site_nav", "spend": 0, "roas": 0.0, "n_ads": 0}
        if len(found) >= 60:
            break

    # 2. Full sitemap.xml crawl (all collection, category, static & product SKU sub-sitemaps; skips duplicate image-only sitemaps)
    try:
        req = urllib.request.Request(f"{origin}/sitemap.xml", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            sm = r.read().decode("utf-8", "replace")
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sm, re.I)
        sub_maps = [u for u in locs if u.lower().endswith(".xml")]
        if sub_maps:
            has_prod_sm = any("product" in u.lower() for u in sub_maps)
            # Fetch all non-duplicate sub-sitemaps (collections, tagalys, static, products — skip redundant image sitemap when products exists)
            chosen = [u for u in sub_maps if not (has_prod_sm and "image" in u.lower())][:12]
            prio = sorted(chosen, key=lambda u: 0 if any(k in u.lower() for k in ("categ", "collect", "tagalys", "static", "menu")) else 1)
            for sub_u in prio:
                is_prod_map = "product" in sub_u.lower()
                try:
                    with urllib.request.urlopen(urllib.request.Request(sub_u, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r2:
                        sm2 = r2.read().decode("utf-8", "replace")
                    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sm2, re.I):
                        if loc.lower().endswith(".xml"):
                            continue
                        base = _norm_base_url(loc)
                        if not base or base in found:
                            continue
                        path = urllib.parse.urlsplit(base).path
                        if not path or path == "/" or skip_pat.search(path) or path.count("/") > 4:
                            continue
                        src_kind = "sitemap_product" if is_prod_map else "sitemap_collection"
                        found[base] = {"url": base, "title": _url_slug_title(base), "source": src_kind, "spend": 0, "roas": 0.0, "n_ads": 0}
                        if len(found) >= 10000:
                            break
                except Exception:  # noqa: BLE001
                    pass
                if len(found) >= 10000:
                    break
        else:
            for loc in locs:
                if loc.lower().endswith(".xml"):
                    continue
                base = _norm_base_url(loc)
                if not base or base in found:
                    continue
                path = urllib.parse.urlsplit(base).path
                if not path or path == "/" or skip_pat.search(path) or path.count("/") > 4:
                    continue
                found[base] = {"url": base, "title": _url_slug_title(base), "source": "sitemap_collection", "spend": 0, "roas": 0.0, "n_ads": 0}
                if len(found) >= 10000:
                    break
    except Exception:  # noqa: BLE001
        pass

    return list(found.values())


def sync_website_context(root: Path, url: str | None = None) -> dict:
    """Pull active offers, sale banners, trust props, live site map & historical UTM template for the brand."""
    import html as _html  # noqa: PLC0415
    cfg = load_config(root)
    site = str(url if url is not None else cfg.get("website_url") or "").strip()
    site_host = urllib.parse.urlsplit(site).netloc.lower() if re.match(r"^https?://", site, re.I) else ""
    wh_pages, utm_tpl = _extract_warehouse_urls_and_utm(Path(root), site_host)

    if not site or not re.match(r"^https?://", site, re.I):
        prev = _read_json(_dir(root) / "website_context.json", {"url": site, "offers": [], "trust_signals": [], "categories": [], "pages": wh_pages, "utm_template": utm_tpl})
        if not prev.get("pages") and wh_pages:
            prev["pages"] = wh_pages
        if not prev.get("utm_template"):
            prev["utm_template"] = utm_tpl
        return prev

    out = {
        "url": _norm_base_url(site) or site,
        "synced_at": datetime.now().isoformat(timespec="seconds"),
        "title": "", "description": "",
        "offers": [], "trust_signals": [], "categories": [],
        "pages": [], "utm_template": utm_tpl,
    }
    crawled: list[dict] = []
    try:
        req = urllib.request.Request(site, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            html_txt = r.read().decode("utf-8", "replace")
        if m := re.search(r"<title[^>]*>(.*?)</title>", html_txt, re.I | re.S):
            out["title"] = _html.unescape(re.sub(r"\s+", " ", m.group(1)).strip())[:160]
        if m := re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', html_txt, re.I):
            out["description"] = _html.unescape(re.sub(r"\s+", " ", m.group(1)).strip())[:320]
        crawled = _crawl_site_pages(site, html_txt)
        txt = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html_txt, flags=re.I | re.S)
        txt = _html.unescape(re.sub(r"\s+", " ", txt))
        seen = set()
        for m in re.finditer(r"[^.!?•|]{0,55}(?:%\s*off|black friday|bfcm|sale|diwali|festive|flat\s+₹|discount|free\s+gift|promo|code)[^.!?•|]{0,75}", txt, re.I):
            s = m.group(0).strip(" -•|")
            kl = s.lower()[:45]
            if len(s) >= 10 and kl not in seen:
                seen.add(kl)
                out["offers"].append(s[:140])
            if len(out["offers"]) >= 8:
                break
        seen_t = set()
        for m in re.finditer(r"[^.!?•|]{0,40}(?:hallmark|certified|return|exchange|buyback|warranty|free shipping|insured|years|customers|orders delivered)[^.!?•|]{0,65}", txt, re.I):
            s = m.group(0).strip(" -•|")
            kl = s.lower()[:40]
            if len(s) >= 10 and kl not in seen_t:
                seen_t.add(kl)
                out["trust_signals"].append(s[:130])
            if len(out["trust_signals"]) >= 8:
                break
    except Exception as e:  # noqa: BLE001
        prev = _read_json(_dir(root) / "website_context.json", None)
        if prev and prev.get("offers"):
            out.update({k: prev[k] for k in ("title", "description", "offers", "trust_signals") if prev.get(k)})
        out["error"] = str(e)[:160]

    # Merge historical winning URLs + live crawled site pages (historical spend/ROAS takes metadata precedence)
    merged: dict[str, dict] = {}
    home_u = _norm_base_url(site)
    if home_u:
        merged[home_u] = {"url": home_u, "title": "Homepage", "source": "homepage", "spend": 0, "roas": 0.0, "n_ads": 0}
    for pg in crawled:
        merged[pg["url"]] = pg
    for pg in wh_pages:
        if pg["url"] in merged:
            merged[pg["url"]].update({
                "spend": pg["spend"], "roas": pg["roas"], "n_ads": pg["n_ads"],
                "title": merged[pg["url"]]["title"] if merged[pg["url"]]["source"] == "site_nav" else pg["title"],
            })
        else:
            merged[pg["url"]] = pg
    pages_list = sorted(
        merged.values(),
        key=lambda x: (
            0 if x["source"] == "homepage" else 1,
            -x.get("spend", 0),
            0 if x["source"] == "site_nav" else 1 if x["source"] == "sitemap_collection" else 2,
            x["title"],
        ),
    )
    # Persist full SKU + collection catalog separately so URL resolution searches ALL 2,000+ SKUs while website_context.json stays fast for UI
    _write_json(_dir(root) / "site_catalog.json", {"url": out["url"], "utm_template": utm_tpl, "total": len(pages_list), "pages": pages_list})
    out["pages_total"] = len(pages_list)
    out["collections_count"] = sum(1 for p in pages_list if p.get("source") in ("site_nav", "sitemap_collection", "historical_ad"))
    out["products_count"] = sum(1 for p in pages_list if p.get("source") == "sitemap_product")
    out["pages"] = [p for p in pages_list if p.get("source") != "sitemap_product"][:80] or pages_list[:80]
    out["categories"] = [p["title"] for p in out["pages"] if p["source"] != "homepage"][:30]
    _write_json(_dir(root) / "website_context.json", out)
    save_config(root, {"website_url": out["url"], "website_synced_at": out["synced_at"]})
    return out


def _apply_utm(url: str, utm_template: str) -> tuple[str, str]:
    """Attach the brand's UTM parameters to a URL unless it already contains utm_ params."""
    u = str(url or "").strip()
    if not u:
        return "", ""
    if "utm_" in u.lower():
        q = urllib.parse.urlsplit(u).query
        return u, q
    tpl = str(utm_template or DEFAULT_UTM_TEMPLATE).strip().lstrip("?&")
    sep = "&" if "?" in u else "?"
    return f"{u}{sep}{tpl}", tpl


def _stem(w: str) -> str:
    w = w.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("es") and not w.endswith(("ces", "ses")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def resolve_destination_url(root: Path, query: str, override_url: str | None = None) -> dict:
    """Resolve the best destination landing page + brand UTMs for a creative.
    1. If override_url is pasted, keep it and append brand UTMs (if missing).
    2. Otherwise cross-reference creative product/category/summary against the brand's live site map + historical winning URLs.
    3. Fall back to the brand's homepage + UTMs."""
    site = _read_json(_dir(root) / "website_context.json", {})
    utm_tpl = str(site.get("utm_template") or DEFAULT_UTM_TEMPLATE)
    home = str(site.get("url") or "").strip()
    if not home:
        try:
            home = str((launch.defaults(root).get("ad") or {}).get("link_url") or "")
        except Exception:  # noqa: BLE001
            home = ""
    home = _norm_base_url(home) or home

    # 1. Explicit media buyer override URL
    ov = str(override_url or "").strip()
    if ov and re.match(r"^https?://", ov, re.I):
        final_u, utm_used = _apply_utm(ov, utm_tpl)
        return {
            "base_url": _norm_base_url(ov) or ov,
            "utm_params": utm_used,
            "final_url": final_u,
            "page_title": _url_slug_title(ov),
            "source": "user_override",
            "reason": "Custom URL pasted by media buyer + brand UTMs applied.",
        }

    # 2. Cross-reference creative query against FULL indexed site catalog (all collections + 2,000+ product SKUs + historical ads)
    catalog = _read_json(_dir(root) / "site_catalog.json", {})
    pages = catalog.get("pages") or site.get("pages") or []
    q_stems = {_stem(w) for w in _tokens(query) if len(w) >= 3}
    best = None
    best_score = 0.0
    for pg in pages:
        u = str(pg.get("url") or "")
        if not u or pg.get("source") == "homepage" or _norm_base_url(u) == home:
            continue
        path_txt = urllib.parse.urlsplit(u).path.replace("/", " ").replace("-", " ").replace("_", " ")
        p_stems = {_stem(w) for w in _tokens(f"{pg.get('title','')} {path_txt}") if len(w) >= 3}
        if not p_stems:
            continue
        overlap = q_stems & p_stems
        if not overlap:
            continue
        # Collection/nav pages win broad category matches; specific multi-token SKU matches win exact product matches!
        score = len(overlap) * 2.5 + (len(overlap) / max(1, len(p_stems))) * 2.2
        src_p = str(pg.get("source") or "")
        if src_p == "site_nav":
            score += 0.9
        elif src_p == "sitemap_collection":
            score += 0.5
        elif src_p == "sitemap_product" and len(overlap) >= 3:
            score += 1.2  # specific SKU match (e.g. "paisley emerald jhumki")
        if _num(pg.get("spend")) >= 50000:
            score += 1.0
        elif _num(pg.get("spend")) >= 5000:
            score += 0.5
        if _num(pg.get("roas")) >= 2.5:
            score += 0.4
        u_l = u.lower()
        if any(s in u_l for s in ("valentine", "akshaya", "rakhi", "diwali", "mother")) and not any(s in (query or "").lower() for s in ("valentine", "akshaya", "rakhi", "diwali", "mother")):
            score -= 3.0
        if score > best_score:
            best_score = score
            best = (pg, sorted(overlap))

    if best and best_score >= 2.5:
        pg, matched = best
        final_u, utm_used = _apply_utm(pg["url"], utm_tpl)
        src = "historical_winner" if _num(pg.get("spend")) > 0 else "auto_matched_site"
        return {
            "base_url": pg["url"],
            "utm_params": utm_used,
            "final_url": final_u,
            "page_title": pg.get("title") or _url_slug_title(pg["url"]),
            "source": src,
            "reason": f"Auto-matched creative ({', '.join(matched[:3])}) → {pg.get('title')} page + brand Meta UTMs.",
        }

    # 3. Fallback to brand homepage + UTMs
    final_u, utm_used = _apply_utm(home, utm_tpl)
    return {
        "base_url": home,
        "utm_params": utm_used,
        "final_url": final_u,
        "page_title": "Homepage",
        "source": "homepage",
        "reason": "General brand creative → brand homepage + Meta UTMs (editable below).",
    }


# ------------------------------------------------------------------ 4. Similarity Search / RAG over Ad Copy Repo & Doc

def _tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]{2,}", str(text or "").lower()) if w not in STOPWORDS]


def _doc_chunks(root: Path) -> list[dict]:
    p = _dir(root) / "ad_copy_doc.md"
    if not p.exists():
        return []
    raw = p.read_text(encoding="utf-8", errors="replace")
    # Clean base64 data URIs or markdown image refs
    raw = re.sub(r"\[image\d+\]:\s*<[^>]+>", "", raw)
    raw = re.sub(r"!\[[^\]]*\]\[[^\]]*\]", "", raw)
    blocks = re.split(r"\n{2,}|\n#\s*", raw)
    out = []
    section = "Master Ad Copy Doc"
    for b in blocks:
        s = re.sub(r"\s+", " ", b).strip()
        if len(s) < 25:
            if 3 <= len(s) <= 50:
                section = s.strip("*# -")
            continue
        out.append({"source": "ad_copy_doc", "section": section[:60], "primary_text": s[:600], "headline": "", "roas": None, "spend": 0, "format": "doc"})
    return out


def retrieve_similar_copies(
    root: Path,
    query: str,
    fmt: str | None = None,
    k: int = 6,
    archetype_hints: dict | None = None,
) -> list[dict]:
    """Archetype-aware TF-IDF cosine similarity search across warehouse ad copies + master Google Doc chunks."""
    repo = _read_json(_dir(root) / "ad_copy_repo.json", {}).get("items") or []
    docs = _doc_chunks(root)
    corpus = []
    for it in repo:
        txt = (
            f"{it.get('campaign_name','')} {it.get('ad_name','')} {it.get('headline','')} "
            f"{it.get('primary_text','')} {it.get('format','')} {it.get('talent','')} "
            f"{it.get('shot_type','')} {it.get('hook_type','')} {it.get('angle','')} {it.get('product_category','')}"
        )
        corpus.append((it, _tokens(txt), "warehouse"))
    for ch in docs:
        txt = f"{ch.get('section','')} {ch.get('primary_text','')}"
        corpus.append((ch, _tokens(txt), "doc"))
    if not corpus:
        return []

    q_toks = _tokens(query)
    N = len(corpus)
    df: Counter = Counter()
    for _, toks, _ in corpus:
        for t in set(toks):
            df[t] += 1

    def tfidf(toks: list[str]) -> dict[str, float]:
        if not toks:
            return {}
        tf = Counter(toks)
        return {t: (1 + math.log(c)) * math.log((N + 1) / (df.get(t, 0) + 1)) for t, c in tf.items()}

    qv = tfidf(q_toks)
    qnorm = math.sqrt(sum(v * v for v in qv.values())) or 1.0
    scored = []
    fmt_l = str(fmt or "").lower()
    hints = archetype_hints or {}
    h_face = hints.get("face_visible")
    h_talent = str(hints.get("talent") or "").lower()
    h_shot = str(hints.get("shot_type") or "").lower()
    h_hook = str(hints.get("hook") or "").lower()
    h_angle = str(hints.get("angle") or "").lower()

    for it, toks, src in corpus:
        dv = tfidf(toks)
        dnorm = math.sqrt(sum(v * v for v in dv.values())) or 1.0
        sim = sum(qv.get(t, 0.0) * v for t, v in dv.items()) / (qnorm * dnorm) if qv else 0.0
        roas = float(it.get("roas") or 0)
        spend = float(it.get("spend") or 0)
        boost = 0.0
        matched_tags = []
        if src == "warehouse":
            boost += min(0.30, roas * 0.045)
            # Penalize known spend bleeders so RAG retrieves winners, not flops
            if spend >= 3000 and roas < 1.5:
                boost -= 0.25
            if it.get("recent_60d"):
                boost += 0.08
            if fmt_l and fmt_l in str(it.get("format") or "").lower():
                boost += 0.10
            # Visual archetype matching (e.g. model face visible, founder, product shot, hook)
            if h_face is not None and it.get("face_visible") is not None and bool(it.get("face_visible")) == bool(h_face):
                boost += 0.14
                matched_tags.append("face_visible" if h_face else "no_face")
            if h_talent and h_talent == str(it.get("talent") or "").lower():
                boost += 0.12
                matched_tags.append(h_talent)
            if h_shot and h_shot in str(it.get("shot_type") or "").lower():
                boost += 0.10
                matched_tags.append(h_shot)
            if h_hook and h_hook == str(it.get("hook_type") or "").lower():
                boost += 0.08
                matched_tags.append(h_hook)
            if h_angle and h_angle == str(it.get("angle") or "").lower():
                boost += 0.06
        else:
            boost += 0.05  # keep brand doc voice examples strongly represented
        score = sim + boost
        scored.append((score, sim, src, it, matched_tags))

    scored.sort(key=lambda x: -x[0])
    picked, seen = [], set()
    w_cnt = d_cnt = 0
    for score, sim, src, it, mtags in scored:
        key = str(it.get("primary_text") or "")[:60].lower()
        if key in seen:
            continue
        if src == "warehouse" and w_cnt >= max(2, k - 2) and any(s == "doc" for _, _, s, _, _ in scored):
            continue
        if src == "doc" and d_cnt >= max(2, k // 2) and any(s == "warehouse" for _, _, s, _, _ in scored):
            continue
        seen.add(key)
        if src == "warehouse":
            w_cnt += 1
        else:
            d_cnt += 1
        picked.append({**it, "source": src, "similarity": round(sim, 3), "score": round(score, 3), "archetype_match": mtags})
        if len(picked) >= k:
            break
    return picked


def retrieve_avoid_patterns(root: Path, archetype_hints: dict | None = None, k: int = 4) -> list[dict]:
    """Return worst-ROAS high-spend historical ads (optionally matching the same visual archetype) so the agent avoids repeating flops."""
    repo = _read_json(_dir(root) / "ad_copy_repo.json", {}).get("items") or []
    hints = archetype_hints or {}
    h_face = hints.get("face_visible")
    h_talent = str(hints.get("talent") or "").lower()
    flops = []
    for it in repo:
        sp = float(it.get("spend") or 0)
        roas = float(it.get("roas") or 0)
        if sp < 3000 or roas >= 2.0:
            continue
        same_arch = (
            (h_face is not None and it.get("face_visible") is not None and bool(it.get("face_visible")) == bool(h_face))
            or (h_talent and h_talent == str(it.get("talent") or "").lower())
        )
        # Prioritize same-archetype flops with highest wasted spend & lowest ROAS
        rank = (1 if same_arch else 0, sp * max(0.2, 2.0 - roas))
        flops.append((rank, same_arch, it))
    flops.sort(key=lambda x: (-x[0][0], -x[0][1]))
    out = []
    for _, same_arch, it in flops[:k]:
        out.append({
            "ad_name": it.get("ad_name") or "",
            "format": it.get("format") or "",
            "talent": it.get("talent") or "",
            "face_visible": it.get("face_visible"),
            "spend": it.get("spend"),
            "roas": it.get("roas"),
            "headline": it.get("headline") or "",
            "excerpt": str(it.get("primary_text") or "")[:180],
            "same_archetype": same_arch,
        })
    return out


# ------------------------------------------------------------------ 5. Playbook Synthesis (6 Living Playbooks)

def _claude_synthesize_ad_copy_playbook(root: Path, doc_excerpt: str, winners: list[dict], recent_themes: list[str], site: dict) -> str | None:
    """Use the owner's local Claude CLI subscription (NOT Anthropic API) to synthesize a crisp Ad Copy Playbook."""
    from core.act import mcp_runner  # noqa: PLC0415
    claude = mcp_runner.find_claude()
    if not claude:
        return None
    prompt = (
        "You are a senior D2C Meta media buyer and direct-response copy strategist. "
        "Synthesize a crisp, structured Markdown playbook titled '# Ad Copy & Structure Playbook' from the brand's "
        "master ad copy doc, top-ROAS historical Meta ads, recent 60-day active themes, and live website offers.\n"
        "Include these exact sections (keep it concise, actionable, rule-based — no fluff):\n"
        "1. ## Brand Voice & Positioning\n"
        "2. ## Winning Copy Structure (Hook → Value/Craft → Trust Bullets → Offer → CTA)\n"
        "3. ## Length, Formatting & Power Phrases (exact recurring brand phrases, emojis, trust markers)\n"
        "4. ## Copy Strategy by Format & Funnel Stage (TOF vs MOF/BOF, Video vs Static vs Carousel)\n"
        "5. ## Active Promo & Seasonal Framing\n"
        "6. ## Guardrails (Never Do)\n\n"
        f"LIVE WEBSITE CONTEXT:\n{json.dumps({k: site.get(k) for k in ('title','offers','trust_signals')}, ensure_ascii=False)}\n\n"
        f"RECENT 60D CAMPAIGN THEMES:\n{json.dumps(recent_themes[:10], ensure_ascii=False)}\n\n"
        f"TOP-ROAS HISTORICAL ADS:\n{json.dumps(winners[:8], ensure_ascii=False)}\n\n"
        f"MASTER AD COPY DOC EXCERPT:\n{doc_excerpt[:7000]}"
    )
    try:
        argv = [claude, "-p", prompt, "--tools", "", "--permission-mode", "dontAsk", "--no-session-persistence"]
        p = subprocess.run(argv, cwd=str(root), capture_output=True, text=True, timeout=90,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=mcp_runner.child_env())
        txt = (p.stdout or "").strip()
        if p.returncode == 0 and len(txt) >= 200 and "# " in txt:
            return txt
    except Exception:  # noqa: BLE001
        pass
    return None


def _warehouse_playbook_stats(root: Path) -> dict:
    """Query DuckDB once for real ABO/CBO, Demographics, Placements, Creative Visual Archetypes,
    Category Gross Profit / Order, Sales Calendar, and Winners vs Flops (every query safely guarded)."""
    out: dict = {
        "budget_levels": [], "audiences": [], "adv_audience": [],
        "age_gender": [], "regions_win": [], "regions_lose": [],
        "placements_win": [], "placements_lose": [],
        "face_split": [], "talent_split": [], "shot_split": [], "body_area_split": [], "length_split": [],
        "archetype_top_copy": {},
        "category_margins": [], "sales_cal": [],
        "existing_vs_new": [], "existing_uplift": [], "live_campaigns": [], "enhancements_impact": [],
        "opt_overall": [], "opt_by_audience": [], "opt_by_format": [], "opt_by_stage": [],
    }
    try:
        con = api._ro(root)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return out

    def _q(sql: str) -> list[dict]:
        try:
            return con.execute(sql).df().to_dict("records")
        except Exception:  # noqa: BLE001
            return []

    try:
        # 1. ABO vs CBO + Audience Types + Advantage+ Audience
        out["budget_levels"] = _q("""
            SELECT COALESCE(a.budget_level, 'Unknown') AS label,
                   COUNT(DISTINCT a.adset_id) AS n_adsets,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
            FROM main.adset_audiences a
            JOIN main.meta_daily_insights m ON m.entity_id = a.adset_id AND m.level = 'adset'
            GROUP BY 1 HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 1000
            ORDER BY spend DESC
        """)
        out["audiences"] = _q("""
            SELECT COALESCE(a.audience_type, 'Unknown') AS label,
                   COUNT(DISTINCT a.adset_id) AS n_adsets,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
            FROM main.adset_audiences a
            JOIN main.meta_daily_insights m ON m.entity_id = a.adset_id AND m.level = 'adset'
            GROUP BY 1 HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 2000
            ORDER BY spend DESC LIMIT 8
        """)
        out["adv_audience"] = _q("""
            SELECT COALESCE(a.advantage_audience, 'unknown') AS label,
                   COUNT(DISTINCT a.adset_id) AS n_adsets,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev
            FROM main.adset_audiences a
            JOIN main.meta_daily_insights m ON m.entity_id = a.adset_id AND m.level = 'adset'
            GROUP BY 1 HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 2000
            ORDER BY spend DESC
        """)

        # 2. Demographics (Age x Gender & Region — last 12 months)
        out["age_gender"] = _q("""
            SELECT age, gender,
                   SUM(TRY_CAST(spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(purchases AS DOUBLE)) AS purch
            FROM raw.meta_account_monthly_by_age_gender
            WHERE TRY_CAST(date_start AS DATE) >= (SELECT max(TRY_CAST(date_start AS DATE)) - INTERVAL 365 DAY FROM raw.meta_account_monthly_by_age_gender)
            GROUP BY 1, 2
            HAVING SUM(TRY_CAST(spend AS DOUBLE)) >= 2000
            ORDER BY (SUM(TRY_CAST(purchase_value AS DOUBLE)) / NULLIF(SUM(TRY_CAST(spend AS DOUBLE)), 0)) DESC
        """)
        reg = _q("""
            SELECT region,
                   SUM(TRY_CAST(spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(purchases AS DOUBLE)) AS purch
            FROM raw.meta_account_monthly_by_region
            WHERE TRY_CAST(date_start AS DATE) >= (SELECT max(TRY_CAST(date_start AS DATE)) - INTERVAL 365 DAY FROM raw.meta_account_monthly_by_region)
            GROUP BY 1
            HAVING SUM(TRY_CAST(spend AS DOUBLE)) >= 5000
        """)
        for r in reg:
            r["roas"] = round((r["rev"] or 0) / r["spend"], 2) if r.get("spend") else 0.0
        out["regions_win"] = sorted(reg, key=lambda x: -x["roas"])[:6]
        out["regions_lose"] = sorted(reg, key=lambda x: x["roas"])[:5]

        # 3. Placements (last 12 months)
        pl = _q("""
            SELECT publisher_platform, platform_position,
                   SUM(TRY_CAST(spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(purchases AS DOUBLE)) AS purch
            FROM raw.meta_account_monthly_by_placement
            WHERE TRY_CAST(date_start AS DATE) >= (SELECT max(TRY_CAST(date_start AS DATE)) - INTERVAL 365 DAY FROM raw.meta_account_monthly_by_placement)
            GROUP BY 1, 2
            HAVING SUM(TRY_CAST(spend AS DOUBLE)) >= 3000
        """)
        for r in pl:
            r["roas"] = round((r["rev"] or 0) / r["spend"], 2) if r.get("spend") else 0.0
        out["placements_win"] = sorted(pl, key=lambda x: -x["roas"])[:7]
        out["placements_lose"] = sorted(pl, key=lambda x: x["roas"])[:6]

        # 4. Creative Visual Archetypes (honoring brand min_spend / max_spend / require_purchase / lookback_mode — includes ads before 24m in all_time!)
        cfg_f = load_config(root)
        el_min_sp = max(1000, int(cfg_f.get("min_spend") or 5000))
        el_max_sp = cfg_f.get("max_spend")
        el_req_p = bool(cfg_f.get("require_purchase", True))
        el_lm = str(cfg_f.get("lookback_mode") or "all_time")
        el_date_w = (
            "" if el_lm == "all_time" else
            f"AND TRY_CAST(m.date AS DATE) >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL {730 if el_lm == '24m' else 365} DAY FROM main.meta_daily_insights)"
        )
        el_having = f"HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= {el_min_sp}"
        if el_max_sp:
            el_having += f" AND SUM(TRY_CAST(m.spend AS DOUBLE)) <= {int(el_max_sp)}"
        if el_req_p:
            el_having += " AND SUM(TRY_CAST(m.purchases AS DOUBLE)) >= 1"

        def _el_group(col: str, limit: int = 8) -> list[dict]:
            return _q(f"""
                WITH per_ad AS (
                    SELECT e.ad_id, ANY_VALUE(CAST(e.{col} AS VARCHAR)) AS label,
                           SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                           SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                           SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
                    FROM main.ad_elements e
                    JOIN main.meta_daily_insights m ON m.entity_id = e.ad_id AND m.level = 'ad'
                    WHERE e.{col} IS NOT NULL {el_date_w}
                    GROUP BY 1
                    {el_having}
                )
                SELECT label, COUNT(*) AS n_ads, SUM(spend) AS spend, SUM(rev) AS rev, SUM(purch) AS purch
                FROM per_ad
                GROUP BY 1
                ORDER BY (SUM(rev) / NULLIF(SUM(spend), 0)) DESC
                LIMIT {limit}
            """)

        out["face_split"] = _el_group("el_first_frame_face_visible", 4)
        out["talent_split"] = _el_group("el_talent", 8)
        out["shot_split"] = _el_group("el_v2_shot_type", 8)
        out["body_area_split"] = _el_group("el_v2_body_area", 8)
        out["length_split"] = _el_group("el_length_bucket", 6)

        # Best winning ad copy per talent / visual archetype
        arch_rows = _q("""
            SELECT COALESCE(e.el_talent, 'unknown') AS talent,
                   CAST(e.el_first_frame_face_visible AS VARCHAR) AS face_vis,
                   c.ad_name, c.headline, c.primary_text,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev
            FROM main.ad_elements e
            JOIN main.meta_creatives c ON c.ad_id = e.ad_id
            JOIN main.meta_daily_insights m ON m.entity_id = e.ad_id AND m.level = 'ad'
            WHERE c.primary_text IS NOT NULL AND length(trim(c.primary_text)) >= 20
            GROUP BY 1, 2, 3, 4, 5
            HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 2500
            ORDER BY (SUM(TRY_CAST(m.purchase_value AS DOUBLE)) / NULLIF(SUM(TRY_CAST(m.spend AS DOUBLE)), 0)) DESC
            LIMIT 40
        """)
        for r in arch_rows:
            t = str(r.get("talent") or "unknown")
            sp = float(r.get("spend") or 0)
            rv = float(r.get("rev") or 0)
            if t not in out["archetype_top_copy"] and sp > 0:
                out["archetype_top_copy"][t] = {
                    "roas": round(rv / sp, 2),
                    "spend": int(round(sp)),
                    "face_vis": r.get("face_vis"),
                    "headline": str(r.get("headline") or "").strip()[:80],
                    "excerpt": str(r.get("primary_text") or "").strip().replace("\n", " ")[:150],
                }

        # 5. Category Gross Margin & Gross Profit per Order (last 90d orders joined with category_margins)
        out["category_margins"] = _q("""
            SELECT o.product_group AS category,
                   COUNT(DISTINCT o.order_id) AS orders,
                   AVG(TRY_CAST(o.net_revenue AS DOUBLE)) AS avg_rev,
                   COALESCE(ANY_VALUE(TRY_CAST(cm.gross_margin_pct AS DOUBLE)), 0) AS margin_pct
            FROM main.orders_enriched o
            LEFT JOIN main.category_margins cm ON lower(cm.product_group) = lower(o.product_group)
            WHERE TRY_CAST(o.order_date AS DATE) >= (SELECT max(TRY_CAST(order_date AS DATE)) - INTERVAL 90 DAY FROM main.orders_enriched)
              AND o.product_group IS NOT NULL AND COALESCE(o.returned, FALSE) = FALSE
            GROUP BY 1
            HAVING COUNT(DISTINCT o.order_id) >= 3
            ORDER BY (AVG(TRY_CAST(o.net_revenue AS DOUBLE)) * COALESCE(ANY_VALUE(TRY_CAST(cm.gross_margin_pct AS DOUBLE)), 25) / 100.0) DESC
            LIMIT 10
        """)

        # 6. Sales calendar (recent/upcoming events)
        out["sales_cal"] = _q("""
            SELECT event_name, start_date, end_date, discount_pct, status
            FROM main.sales_calendar
            WHERE TRY_CAST(start_date AS DATE) >= CURRENT_DATE - INTERVAL 30 DAY
              AND TRY_CAST(start_date AS DATE) <= CURRENT_DATE + INTERVAL 60 DAY
            ORDER BY TRY_CAST(start_date AS DATE) ASC LIMIT 8
        """)

        # 7. Existing Campaign vs New Campaign launches (24m spend starvation & ROAS)
        out["existing_vs_new"] = _q("""
            WITH camp_span AS (
                SELECT campaign_id, MIN(TRY_CAST(date AS DATE)) AS camp_start
                FROM main.meta_daily_insights
                WHERE level = 'campaign' AND TRY_CAST(spend AS DOUBLE) > 0
                GROUP BY 1
            ),
            ad_span AS (
                SELECT entity_id AS ad_id, ANY_VALUE(campaign_id) AS campaign_id,
                       MIN(TRY_CAST(date AS DATE)) AS ad_start,
                       SUM(TRY_CAST(spend AS DOUBLE)) AS ad_spend,
                       SUM(TRY_CAST(purchase_value AS DOUBLE)) AS ad_rev
                FROM main.meta_daily_insights
                WHERE level = 'ad' AND TRY_CAST(spend AS DOUBLE) > 0
                GROUP BY 1
            )
            SELECT CASE WHEN DATE_DIFF('day', c.camp_start, a.ad_start) > 7 THEN 'Added to Existing Campaign' ELSE 'Launched in New Campaign' END AS label,
                   COUNT(*) AS n_ads,
                   SUM(CASE WHEN a.ad_spend >= 3000 THEN 1 ELSE 0 END) AS got_3k_spend,
                   SUM(CASE WHEN a.ad_spend < 1000 THEN 1 ELSE 0 END) AS starved_under_1k,
                   AVG(a.ad_spend) AS avg_spend,
                   MEDIAN(a.ad_spend) AS med_spend,
                   SUM(a.ad_spend) AS spend,
                   SUM(a.ad_rev) AS rev
            FROM ad_span a
            JOIN camp_span c ON c.campaign_id = a.campaign_id
            WHERE a.ad_start >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL 730 DAY FROM main.meta_daily_insights)
            GROUP BY 1 ORDER BY 1
        """)

        # 8. Campaign Pre-7d vs Post-14d ROAS & daily spend uplift when adding ads into an existing running campaign
        out["existing_uplift"] = _q("""
            WITH camp_start AS (
                SELECT campaign_id, MIN(TRY_CAST(date AS DATE)) AS c_start
                FROM main.meta_daily_insights WHERE level = 'campaign' AND TRY_CAST(spend AS DOUBLE) > 0
                GROUP BY 1
            ),
            add_events AS (
                SELECT a.campaign_id, a.ad_start AS ev_date, COUNT(*) AS n_added
                FROM (
                    SELECT entity_id, ANY_VALUE(campaign_id) AS campaign_id, MIN(TRY_CAST(date AS DATE)) AS ad_start
                    FROM main.meta_daily_insights WHERE level = 'ad' AND TRY_CAST(spend AS DOUBLE) > 0
                    GROUP BY 1
                ) a
                JOIN camp_start c ON c.campaign_id = a.campaign_id
                WHERE DATE_DIFF('day', c.c_start, a.ad_start) > 14
                  AND a.ad_start >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL 730 DAY FROM main.meta_daily_insights)
                GROUP BY 1, 2
            ),
            pre_post AS (
                SELECT e.campaign_id, e.ev_date, e.n_added,
                       SUM(CASE WHEN TRY_CAST(m.date AS DATE) BETWEEN e.ev_date - INTERVAL 7 DAY AND e.ev_date - INTERVAL 1 DAY THEN TRY_CAST(m.spend AS DOUBLE) ELSE 0 END) AS pre_spend,
                       SUM(CASE WHEN TRY_CAST(m.date AS DATE) BETWEEN e.ev_date - INTERVAL 7 DAY AND e.ev_date - INTERVAL 1 DAY THEN TRY_CAST(m.purchase_value AS DOUBLE) ELSE 0 END) AS pre_rev,
                       SUM(CASE WHEN TRY_CAST(m.date AS DATE) BETWEEN e.ev_date AND e.ev_date + INTERVAL 13 DAY THEN TRY_CAST(m.spend AS DOUBLE) ELSE 0 END) AS post_spend,
                       SUM(CASE WHEN TRY_CAST(m.date AS DATE) BETWEEN e.ev_date AND e.ev_date + INTERVAL 13 DAY THEN TRY_CAST(m.purchase_value AS DOUBLE) ELSE 0 END) AS post_rev
                FROM add_events e
                JOIN main.meta_daily_insights m ON m.campaign_id = e.campaign_id AND m.level = 'campaign'
                WHERE TRY_CAST(m.date AS DATE) BETWEEN e.ev_date - INTERVAL 7 DAY AND e.ev_date + INTERVAL 13 DAY
                GROUP BY 1, 2, 3
                HAVING pre_spend >= 5000 AND post_spend >= 5000
            )
            SELECT COUNT(*) AS n_events,
                   SUM(CASE WHEN (post_rev/post_spend) > (pre_rev/pre_spend) THEN 1 ELSE 0 END) AS roas_improved,
                   SUM(CASE WHEN (post_spend/14.0) > (pre_spend/7.0) THEN 1 ELSE 0 END) AS daily_spend_scaled,
                   SUM(CASE WHEN (post_spend/14.0) > (pre_spend/7.0) AND (post_rev/post_spend) >= (pre_rev/pre_spend) * 0.95 THEN 1 ELSE 0 END) AS scaled_and_sustained,
                   AVG(pre_rev / NULLIF(pre_spend, 0)) AS avg_pre_roas,
                   AVG(post_rev / NULLIF(post_spend, 0)) AS avg_post_roas,
                   AVG(pre_spend / 7.0) AS avg_pre_daily_spend,
                   AVG(post_spend / 14.0) AS avg_post_daily_spend
            FROM pre_post
        """)

        # 9. Currently live running campaigns (last 7d)
        out["live_campaigns"] = _q("""
            SELECT CAST(entity_id AS VARCHAR) AS campaign_id,
                   ANY_VALUE(entity_name) AS name,
                   MIN(TRY_CAST(date AS DATE)) AS first_7d,
                   SUM(TRY_CAST(spend AS DOUBLE)) AS spend_7d,
                   SUM(TRY_CAST(spend AS DOUBLE)) / 7.0 AS daily_spend,
                   SUM(TRY_CAST(purchase_value AS DOUBLE)) / NULLIF(SUM(TRY_CAST(spend AS DOUBLE)), 0) AS roas_7d,
                   SUM(TRY_CAST(purchases AS DOUBLE)) AS purch_7d
            FROM main.meta_daily_insights
            WHERE level = 'campaign'
              AND TRY_CAST(date AS DATE) >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL 6 DAY FROM main.meta_daily_insights WHERE level='campaign')
            GROUP BY 1
            HAVING SUM(TRY_CAST(spend AS DOUBLE)) >= 500
            ORDER BY spend_7d DESC LIMIT 8
        """)

        # 10. Meta Advantage+ Creative Enhancements ON vs OFF empirical ROAS proof
        out["enhancements_impact"] = _q("""
            SELECT CASE WHEN LOWER(CAST(rc.advantage_plus_creative_on AS VARCHAR)) = 'true' THEN 'Enhancements ON' ELSE 'Enhancements OFF' END AS label,
                   COUNT(DISTINCT rc.ad_id) AS n_ads,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
            FROM raw.meta_creatives rc
            JOIN main.meta_daily_insights m ON m.entity_id = rc.ad_id AND m.level = 'ad'
            WHERE rc.advantage_plus_creative_on IS NOT NULL
            GROUP BY 1 ORDER BY spend DESC
        """)

        # 11. Conversion Optimization Goal: VALUE (Maximise value) vs OFFSITE_CONVERSIONS (Maximise conversions)
        out["opt_overall"] = _q("""
            SELECT a.optimisation AS opt,
                   COUNT(DISTINCT a.adset_id) AS n_adsets,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
            FROM main.adset_audiences a
            JOIN main.meta_daily_insights m ON m.entity_id = a.adset_id AND m.level = 'adset'
            WHERE a.optimisation IN ('VALUE', 'OFFSITE_CONVERSIONS')
            GROUP BY 1 HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 2000
            ORDER BY spend DESC
        """)
        out["opt_by_audience"] = _q("""
            SELECT COALESCE(a.audience_type, 'unknown') AS slice, a.optimisation AS opt,
                   COUNT(DISTINCT a.adset_id) AS n_adsets,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
            FROM main.adset_audiences a
            JOIN main.meta_daily_insights m ON m.entity_id = a.adset_id AND m.level = 'adset'
            WHERE a.optimisation IN ('VALUE', 'OFFSITE_CONVERSIONS')
            GROUP BY 1, 2 HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 5000
            ORDER BY 1, spend DESC
        """)
        out["opt_by_format"] = _q("""
            SELECT COALESCE(c.format, 'unknown') AS slice, a.optimisation AS opt,
                   COUNT(DISTINCT c.ad_id) AS n_ads,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
            FROM main.meta_creatives c
            JOIN main.adset_audiences a ON a.adset_id = c.adset_id
            JOIN main.meta_daily_insights m ON m.entity_id = c.ad_id AND m.level = 'ad'
            WHERE a.optimisation IN ('VALUE', 'OFFSITE_CONVERSIONS')
            GROUP BY 1, 2 HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 5000
            ORDER BY 1, spend DESC
        """)
        out["opt_by_stage"] = _q("""
            SELECT COALESCE(a.funnel_stage, 'unknown') AS slice, a.optimisation AS opt,
                   COUNT(DISTINCT a.adset_id) AS n_adsets,
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
            FROM main.adset_audiences a
            JOIN main.meta_daily_insights m ON m.entity_id = a.adset_id AND m.level = 'adset'
            WHERE a.optimisation IN ('VALUE', 'OFFSITE_CONVERSIONS')
            GROUP BY 1, 2 HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 5000
            ORDER BY 1, spend DESC
        """)
    finally:
        con.close()
    return out


def _num(v, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return default if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError):
        return default


def _fmt_roas_row(r: dict, label_key: str = "label") -> str:
    sp = _num(r.get("spend"))
    rv = _num(r.get("rev"))
    roas = round(rv / sp, 2) if sp > 0 else 0.0
    lbl = str(r.get(label_key) or "—").replace("_", " ")
    n = r.get("n_ads") if r.get("n_ads") is not None else r.get("n_adsets")
    n_txt = f"{int(_num(n))}" if n is not None else f"{int(_num(r.get('purch')))}"
    return f"| {lbl} | {n_txt} | ₹{int(round(sp)):,} | **{roas:.2f}×** |"


def _build_deterministic_playbooks(root: Path, repo: dict, site: dict, cfg: dict) -> dict[str, str]:
    """Generate all 10 playbooks deterministically from real DuckDB performance, ad copy repo, and website facts."""
    from core.act import launch_defaults  # noqa: PLC0415
    d = launch.defaults(root)
    st = _warehouse_playbook_stats(root)
    data = d.get("data") or {}
    ins = d.get("insight") or {}
    camp = d.get("campaign") or {}
    adset = d.get("adset") or {}
    naming = d.get("naming") or {}
    items = repo.get("items") or []
    winners = sorted([x for x in items if (x.get("spend") or 0) >= 3000], key=lambda x: -(x.get("roas") or 0))[:10]
    losers = sorted([x for x in items if (x.get("spend") or 0) >= 3000], key=lambda x: (x.get("roas") or 0))[:10]
    recent = [x for x in items if x.get("recent_60d")][:12]
    recent_camps = list(dict.fromkeys(x.get("campaign_name") for x in recent if x.get("campaign_name")))[:8]
    acct_roas = float((data.get("account") or {}).get("roas") or 0)

    bd = {}
    try:
        from core.console import plan_next  # noqa: PLC0415
        bd = plan_next.board(root)
    except Exception:  # noqa: BLE001
        pass
    blocks = {b["id"]: b for b in (bd.get("blocks") or [])}
    what_b = blocks.get("what") or {}
    where_b = blocks.get("where") or {}
    who_b = blocks.get("who") or {}
    how_b = blocks.get("how") or {}

    def _chart_lines(blk: dict, cid: str, n: int = 5) -> list[str]:
        for ch in blk.get("charts") or []:
            if ch.get("id") == cid:
                its = ((ch.get("periods") or {}).get("all") or {}).get("items") or []
                return [f"- **{x['label']}**: {x.get('value')}× ({round((x.get('share') or 0)*100)}% of spend, {x.get('conf') or 'read'})" for x in its[:n]]
        return []

    # 1. Ad Copy Playbook
    doc_p = _dir(root) / "ad_copy_doc.md"
    doc_bytes = doc_p.stat().st_size if doc_p.exists() else 0
    win_lines = [f"- **{w.get('roas')}× ROAS** (`{w.get('format')}`, ₹{int(w.get('spend') or 0):,}): *{w.get('headline') or 'No headline'}* — {w.get('primary_text','')[:140].replace(chr(10),' ')}" for w in winners[:6]]
    ad_copy_md = "\n".join([
        "# Ad Copy & Structure Playbook",
        "",
        f"> Grounded in {len(items)} historical ads ({repo.get('recent_60d_count', 0)} active in last 60d) + master copy doc ({doc_bytes:,} bytes).",
        "",
        "## Winning Copy Insights",
        f"- {(ins.get('copy') or {}).get('text') or 'Offer-led and clear benefit-first copy outperforms generic lifestyle copy.'}",
        f"- {(ins.get('creatives') or {}).get('text') or 'Lead with a scroll-stopping hook in line 1 before product details.'}",
        "",
        "## Standard Ad Copy Architecture",
        "1. **Line 1 (Hook)**: Question hook, customer review quote, or direct sale/occasion announcement.",
        "2. **Lines 2–3 (Product & Craft Value)**: Specific material/craft detail and everyday wearability or gifting moment.",
        "3. **Trust Bullets**: Include concrete brand guarantees from website/doc (certification, returns, exchange/buyback, customer count).",
        "4. **Offer & CTA**: Mirror active promo framing (e.g., percentage off / live sale) and close with a crisp action.",
        "",
        "## Top-ROAS Proven Examples",
        *(win_lines or ["- No historical ads with sufficient spend yet; pull examples from the master ad copy doc."]),
        "",
        "## Guardrails",
        "- Keep primary text scannable with short paragraphs and line breaks (125–280 chars sweet spot; headlines ≤ 40 chars).",
        "- Never invent discount percentages or guarantees not confirmed in Live Promos or the Master Ad Copy Doc.",
    ])

    # 2. Creative Visuals & Archetypes Playbook (Model face vs Product vs Founder/UGC — What worked & best paired copy!)
    face_rows = [_fmt_roas_row({**r, "label": "Model / Human Face Visible" if str(r["label"]).lower() == "true" else "No Face (Product / Hands / Graphic)"}) for r in st["face_split"]]
    talent_rows = [_fmt_roas_row(r) for r in st["talent_split"]]
    shot_rows = [_fmt_roas_row(r) for r in st["shot_split"]]
    body_rows = [_fmt_roas_row(r) for r in st["body_area_split"]]
    pair_lines = []
    for tal, info in list(st["archetype_top_copy"].items())[:6]:
        pair_lines.append(
            f"- **When creative has `{tal.replace('_',' ')}`** (face visible: `{info.get('face_vis')}` · top winner **{info['roas']}× ROAS**, ₹{info['spend']:,}): "
            f"pair with headline *{info['headline'] or 'product-first'}* — \"{info['excerpt']}\""
        )
    archetypes_md = "\n".join([
        "# Creative Visuals & Archetypes Playbook",
        "",
        "> Maps what appears in the frame (model face, founder talking head, hands try-on, product close-up, review card) directly to past ROAS and the best-matching ad copy pattern.",
        "",
        "## Human / Model Face in First Frame (What Worked vs Didn't)",
        *(["| Visual Signal | Ads | Spend | ROAS |", "|---|---:|---:|---:|", *face_rows] if face_rows else ["- Tag creatives via Gemini Vision to build face-vs-product benchmarks."]),
        "",
        "## Performance by Talent / Subject Type",
        *(["| Talent Type | Ads | Spend | ROAS |", "|---|---:|---:|---:|", *talent_rows] if talent_rows else ["- No talent-tagged historical ads yet."]),
        "",
        "## Performance by Shot Type & Body Area",
        *(["| Shot Type | Ads | Spend | ROAS |", "|---|---:|---:|---:|", *shot_rows] if shot_rows else []),
        "",
        *(["| Body Area / Framing | Ads | Spend | ROAS |", "|---|---:|---:|---:|", *body_rows] if body_rows else []),
        "",
        "## Best Copy Pairing by Creative Visual Archetype",
        *(pair_lines or ["- Pair model-face creatives with trust + wearability hooks; pair product macro shots with craft/spec + pricing clarity; pair review cards with social-proof headlines."]),
    ])

    # 3. Creative Formats & Aspect Ratios Playbook
    fmt_lines = _chart_lines(what_b, "formats", 6)
    hook_lines = _chart_lines(what_b, "hook_type", 5)
    angle_lines = _chart_lines(what_b, "angle", 5)
    len_rows = [_fmt_roas_row(r) for r in st["length_split"]]
    creative_md = "\n".join([
        "# Formats & Aspect Ratios Playbook",
        "",
        "## Performance by Format",
        *(fmt_lines or ["- Evaluate Video, Single Image, Carousel, and Catalogue separately so Meta optimizes delivery cleanly."]),
        "",
        "## Video Length & Static Buckets",
        *(["| Length Bucket | Ads | Spend | ROAS |", "|---|---:|---:|---:|", *len_rows] if len_rows else ["- Keep hooks under 3 seconds; test concise <20s cutdowns alongside static hero frames."]),
        "",
        "## Multi-Creative Autonomous Grouping Rules",
        "- **9:16 Vertical (Video/Image)**: Route into dedicated **Reels & Stories** ad sets (`instagram:reels`, `instagram:story`, `facebook:facebook_reels`, `facebook:story`) so vertical media fills full screen with zero awkward feed cropping.",
        "- **4:5 & 1:1 Portrait/Square**: Route into dedicated **Feeds & Explore** ad sets (`instagram:stream`, `facebook:feed`, `instagram:explore`, `instagram:profile_feed`).",
        "- **Mixed Formats Dropped Together**: Split Video vs Static and 9:16 vs Feed into separate ad sets under one campaign, targeting 3–6 ads per ad set.",
        "",
        "## Top Hooks & Angles",
        *(hook_lines[:4] or []),
        *(angle_lines[:4] or []),
    ])

    # 4. ABO vs CBO & Budgets Playbook
    bl_rows = [_fmt_roas_row(r) for r in st["budget_levels"]]
    how_facts = [f"- **{x['label']}**: {x['value']} ({x.get('sub','')})" for x in (how_b.get("facts") or [])]
    cm_rows = []
    for r in st["category_margins"][:8]:
        rev = _num(r.get("avg_rev"))
        mp = _num(r.get("margin_pct"))
        gp = rev * (mp / 100.0) if mp > 0 else 0
        cm_rows.append(f"| {r['category']} | {int(_num(r.get('orders')))} | ₹{int(round(rev)):,} | {mp:.1f}% | **₹{int(round(gp)):,}** |")
    metric_lbl = {"roas": "ROAS first", "poas": "Profit margin (POAS)", "gp_per_order": "Gross profit per order"}.get(cfg.get("primary_metric", "roas"), "ROAS first")
    structure_md = "\n".join([
        "# ABO vs CBO & Budgets Playbook",
        "",
        "## CBO vs ABO Historical Performance",
        *(["| Budget Level | Ad Sets | Spend | ROAS |", "|---|---:|---:|---:|", *bl_rows] if bl_rows else ["- Default to CBO for scaling proven mixes; use ABO when isolating a new creative test or fixed per-adset budget."]),
        "",
        "## When to Use CBO vs ABO",
        "- **Use CBO (Default for Scaling)**: When launching 2–3 complementary ad sets (e.g., 9:16 Reels + 4:5 Feeds) and letting Meta shift spend to the highest-return ad set.",
        "- **Use ABO (Controlled Testing)**: When testing a brand-new visual archetype, new offer, or forcing guaranteed delivery to a small Retargeting or new-format ad set (or whenever the media buyer says *'use ABO'*).",
        "",
        "## Launch Budget & Naming Defaults",
        f"- **Default Budget Level**: **{camp.get('budget_level', 'CBO')}** — {(d.get('why') or {}).get('structure') or ''}",
        f"- **Launch Daily Budget**: **₹{int(camp.get('daily_budget') or 5000):,}/day** — {(d.get('why') or {}).get('budget') or ''}",
        f"- **Optimization Goal**: **{(d.get('setup') or {}).get('optimization_goal', 'VALUE')}** — {(d.get('why') or {}).get('optimisation') or ''}",
        f"- **Primary Launch Priority**: **{metric_lbl}**",
        f"- **Break-even ROAS**: **{data.get('breakeven_roas', '—')}×**",
        f"- **Naming Convention**: `{naming.get('template', '{prefix} - {stage} - {name} - {dd/mm}')}` (prefix `{naming.get('prefix', '')}`)",
        *how_facts,
        "",
        "## Gross Profit per Order & Category Margins (Last 90d)",
        *(["| Product Group | 90d Orders | Avg Item Rev | Gross Margin | Est. GP / Order |", "|---|---:|---:|---:|---:|", *cm_rows] if cm_rows else ["- Sync COGS & orders to unlock category-level Gross Profit per Order targets."]),
        "",
        "## Scaling & Density Guardrails",
        f"- {(ins.get('structure') or {}).get('text') or 'Prefer 3–6 ads per ad set for faster Meta learning.'}",
        f"- {(ins.get('budget') or {}).get('text') or 'Keep budget raises within 20% per step.'}",
    ])

    # 5. Conversion Optimization Goal Playbook (Maximise Value vs Maximise Number of Conversions)
    def _opt_label(code: str) -> str:
        return "Maximise value (`VALUE`)" if code == "VALUE" else "Maximise conversions (`OFFSITE_CONVERSIONS`)"

    def _opt_row(r: dict, include_slice: bool = False) -> str:
        sp = _num(r.get("spend"))
        rv = _num(r.get("rev"))
        pu = _num(r.get("purch"))
        roas = round(rv / sp, 2) if sp > 0 else 0.0
        aov = int(round(rv / pu)) if pu > 0 else 0
        cpa = int(round(sp / pu)) if pu > 0 else 0
        opt_l = _opt_label(str(r.get("opt") or ""))
        if include_slice:
            sl = str(r.get("slice") or "—").replace("_", " ").title()
            return f"| {sl} | {opt_l} | ₹{int(round(sp)):,} | {int(round(pu))} | ₹{aov:,} | **{roas:.2f}×** |"
        return f"| {opt_l} | {int(_num(r.get('n_adsets')))} | ₹{int(round(sp)):,} | {int(round(pu))} | ₹{aov:,} | ₹{cpa:,} | **{roas:.2f}×** |"

    opt_ov_rows = [_opt_row(r, False) for r in st["opt_overall"]]
    opt_aud_rows = [_opt_row(r, True) for r in st["opt_by_audience"]]
    opt_fmt_rows = [_opt_row(r, True) for r in st["opt_by_format"]]
    opt_stg_rows = [_opt_row(r, True) for r in st["opt_by_stage"]]

    val_r = next((r for r in st["opt_overall"] if r.get("opt") == "VALUE"), None)
    conv_r = next((r for r in st["opt_overall"] if r.get("opt") == "OFFSITE_CONVERSIONS"), None)
    if val_r and conv_r:
        v_roas = round(_num(val_r["rev"]) / max(1, _num(val_r["spend"])), 2)
        c_roas = round(_num(conv_r["rev"]) / max(1, _num(conv_r["spend"])), 2)
        v_aov = int(round(_num(val_r["rev"]) / max(1, _num(val_r["purch"]))))
        c_aov = int(round(_num(conv_r["rev"]) / max(1, _num(conv_r["purch"]))))
        opt_summary = (
            f"**Account Proof**: `VALUE` (Maximise value of conversions) delivers **{v_roas:.2f}× ROAS** and **₹{v_aov:,} AOV** vs "
            f"`OFFSITE_CONVERSIONS` (Maximise number of conversions) at **{c_roas:.2f}× ROAS** and **₹{c_aov:,} AOV**."
        )
    else:
        opt_summary = "Compare `VALUE` (Maximise value of conversions) vs `OFFSITE_CONVERSIONS` (Maximise number of conversions) by audience and format to pick the right bidding signal."

    # Build crisp per-slice winners (audience & format)
    def _slice_rules(rows: list[dict], heading: str) -> list[str]:
        by_s: dict[str, dict[str, dict]] = {}
        for r in rows:
            s = str(r.get("slice") or "").lower()
            sp, rv, pu = _num(r.get("spend")), _num(r.get("rev")), _num(r.get("purch"))
            by_s.setdefault(s, {})[str(r.get("opt"))] = {
                "roas": round(rv / sp, 2) if sp > 0 else 0.0,
                "aov": int(round(rv / pu)) if pu > 0 else 0,
                "spend": sp,
            }
        lines = []
        for s, mp in by_s.items():
            if "VALUE" in mp and "OFFSITE_CONVERSIONS" in mp:
                v, c = mp["VALUE"], mp["OFFSITE_CONVERSIONS"]
                win = "Maximise value (`VALUE`)" if v["roas"] >= c["roas"] else "Maximise conversions (`OFFSITE_CONVERSIONS`)"
                lines.append(
                    f"- **{heading} — {s.replace('_', ' ').title()}**: Use **{win}** "
                    f"(`VALUE` {v['roas']:.2f}× · ₹{v['aov']:,} AOV vs `OFFSITE_CONVERSIONS` {c['roas']:.2f}× · ₹{c['aov']:,} AOV)."
                )
        return lines

    slice_rule_lines = _slice_rules(st["opt_by_format"], "Format") + _slice_rules(st["opt_by_audience"], "Audience")
    optimization_goal_md = "\n".join([
        "# Conversion Goal Playbook: Maximise Value vs Maximise Conversions",
        "",
        f"> {opt_summary}",
        "",
        "## Account-Wide Performance: Maximise Value vs Maximise Number of Conversions",
        *(["| Conversion Goal | Ad Sets | Spend | Purchases | Avg Order Value | CPA | ROAS |",
           "|---|---:|---:|---:|---:|---:|---:|", *opt_ov_rows]
          if opt_ov_rows else ["- Not enough historical conversion optimization data yet."]),
        "",
        "## Data-Backed Rules by Creative Format & Audience",
        *(slice_rule_lines or [
            "- Use **Maximise value (`VALUE`)** for high-AOV / Gross Profit per Order objectives and Video/Broad campaigns.",
            "- Use **Maximise number of conversions (`OFFSITE_CONVERSIONS`)** when testing new lower-ticket creatives, Carousels, or when purchase volume is needed to exit Meta's learning phase.",
        ]),
        "",
        "## Breakdown by Creative Format",
        *(["| Format | Conversion Goal | Spend | Purchases | AOV | ROAS |", "|---|---|---:|---:|---:|---:|", *opt_fmt_rows]
          if opt_fmt_rows else ["- No format-level optimization split available."]),
        "",
        "## Breakdown by Audience Type",
        *(["| Audience | Conversion Goal | Spend | Purchases | AOV | ROAS |", "|---|---|---:|---:|---:|---:|", *opt_aud_rows]
          if opt_aud_rows else ["- No audience-level optimization split available."]),
        "",
        "## Breakdown by Funnel Stage",
        *(["| Stage | Conversion Goal | Spend | Purchases | AOV | ROAS |", "|---|---|---:|---:|---:|---:|", *opt_stg_rows]
          if opt_stg_rows else ["- No funnel-stage optimization split available."]),
    ])

    # 6. Existing vs New Campaign Playbook (Playbook #11: spend starvation, ROAS & pre/post uplift)
    evn_rows = []
    ex_starve_pct = None
    new_starve_pct = None
    ex_med = 0
    new_med = 0
    for r in st["existing_vs_new"]:
        n_ads = max(1, int(_num(r.get("n_ads"))))
        got3k = int(_num(r.get("got_3k_spend")))
        starv = int(_num(r.get("starved_under_1k")))
        starv_pct = round(starv * 100.0 / n_ads, 1)
        got3k_pct = round(got3k * 100.0 / n_ads, 1)
        med = int(round(_num(r.get("med_spend"))))
        sp = _num(r.get("spend"))
        rv = _num(r.get("rev"))
        roas = round(rv / sp, 2) if sp > 0 else 0.0
        if "Existing" in str(r.get("label")):
            ex_starve_pct, ex_med = starv_pct, med
        else:
            new_starve_pct, new_med = starv_pct, med
        evn_rows.append(f"| {r['label']} | {n_ads} | {got3k_pct:.0f}% | {starv_pct:.0f}% | ₹{med:,} | ₹{int(round(sp)):,} | **{roas:.2f}×** |")

    up = st["existing_uplift"][0] if st["existing_uplift"] else None
    up_lines = []
    if up and int(_num(up.get("n_events"))) > 0:
        n_ev = int(_num(up.get("n_events")))
        imp = int(_num(up.get("roas_improved")))
        scl = int(_num(up.get("daily_spend_scaled")))
        sus = int(_num(up.get("scaled_and_sustained")))
        up_lines = [
            f"- **Injection Events Audited (Pre-7d vs Post-14d, ≥₹5k spend)**: **{n_ev}** events",
            f"- **Campaign ROAS Improved**: **{imp}/{n_ev}** ({round(imp*100/n_ev)}%) — avg Pre ROAS **{_num(up.get('avg_pre_roas')):.2f}×** → Post ROAS **{_num(up.get('avg_post_roas')):.2f}×**",
            f"- **Daily Spend Scaled Up**: **{scl}/{n_ev}** ({round(scl*100/n_ev)}%) — avg daily spend **₹{int(round(_num(up.get('avg_pre_daily_spend')))):,}** → **₹{int(round(_num(up.get('avg_post_daily_spend')))):,}**",
            f"- **Scaled Spend AND Sustained ROAS (≥95% of pre-ROAS)**: **{sus}/{n_ev}** ({round(sus*100/n_ev)}%)",
        ]
    live_rows = [
        f"| {str(r.get('name') or '')[:55]} | ₹{int(round(_num(r.get('daily_spend')))):,}/day | ₹{int(round(_num(r.get('spend_7d')))):,} | **{_num(r.get('roas_7d')):.2f}×** |"
        for r in st["live_campaigns"]
    ]
    starv_rule = (
        f"**Default to a NEW Campaign (or isolated ABO test)**: Adding new ads into old existing campaigns starved **{ex_starve_pct:.0f}%** of ads under ₹1,000 (median spend ₹{ex_med:,} vs ₹{new_med:,} in new campaigns)."
        if (ex_starve_pct is not None and ex_starve_pct >= 50) else
        "Adding new creatives into an existing high-ROAS campaign gets healthy spend — prefer adding into an existing matching-theme CBO unless testing a radically new format, audience, or offer."
    )
    launch_placement_md = "\n".join([
        "# Existing Campaign vs New Campaign Playbook",
        "",
        f"> **Core Rule**: {starv_rule}",
        "",
        "## 24-Month Historical Proof: Added to Existing vs Launched in New Campaign",
        *(["| Launch Path | Ads | Got ≥₹3k Spend | Starved (<₹1k) | Median Spend | Total Spend | Blended ROAS |",
           "|---|---:|---:|---:|---:|---:|---:|", *evn_rows]
          if evn_rows else ["- Not enough 24-month campaign history yet; default to New Campaign for isolated testing."]),
        "",
        "## Did Adding Ads to an Existing Campaign Lift Overall Campaign ROAS & Scale?",
        *(up_lines or ["- No qualifying ≥₹5k pre/post existing-campaign injection events recorded yet."]),
        "",
        "## Decision Rules (Autonomous Launch Applies Automatically)",
        "- **Launch a NEW Campaign when**: testing a new visual archetype, new product category, new promo theme (e.g. BFCM / Festive), or when historical existing-campaign starvation exceeds 50%.",
        "- **Add to an EXISTING Running Campaign when**: refreshing a young (<14d) high-ROAS matching-theme campaign with the same format & audience, OR when the media buyer explicitly toggles 'Add to Existing Campaign'.",
        "- **Protect Spend**: When adding into a running CBO that already has dominant winners, prefer creating a dedicated new ad set or using ABO / minimum ad set spend so Meta cannot starve the new creative.",
        "",
        "## Currently Active Running Campaigns (Last 7d)",
        *(["| Running Campaign | Daily Spend | 7d Spend | 7d ROAS |", "|---|---:|---:|---:|", *live_rows]
          if live_rows else ["- No currently active campaigns detected in the last 7 days."]),
    ])

    # 6. Audiences & Funnel Playbook
    aud_rows = [_fmt_roas_row(r) for r in st["audiences"]]
    adv_rows = [_fmt_roas_row(r) for r in st["adv_audience"]]
    audiences_md = "\n".join([
        "# Audiences & Funnel Playbook",
        "",
        "## Performance by Audience Type",
        f"- {(ins.get('audience') or {}).get('text') or (d.get('why') or {}).get('audience') or 'Broad leads prospecting scale; Retargeting captures warm intent.'}",
        "",
        *(["| Audience Type | Ad Sets | Spend | ROAS |", "|---|---:|---:|---:|", *aud_rows] if aud_rows else []),
        "",
        "## Advantage+ Audience: ON vs OFF",
        *(["| Advantage+ Audience | Ad Sets | Spend | ROAS |", "|---|---:|---:|---:|", *adv_rows] if adv_rows else ["- Keep Advantage+ Audience OFF (`ADVERTISER_REQUESTED_OFF`) so age/gender and buyer exclusions remain strict hard limits."]),
        "",
        "## Exclusions & Funnel Routing",
        f"- **TOF Prospecting**: Broad (primary) or proven Lookalike; ALWAYS excludes past-buyer custom audiences ({len(adset.get('exclusions') or [])} buyer audiences locked in defaults).",
        "- **MOF / BOF Retargeting**: Route price-drop, review/testimonial, and BFCM/urgency creatives to warm visitors (180d Website Visitors + ATC + 365d Engagers, excluding recent buyers).",
    ])

    # 6. Demographics Playbook (Age × Gender + Regions — Winners vs Bleeders!)
    ag_win, ag_lose = [], []
    for r in st["age_gender"]:
        sp = _num(r.get("spend"))
        rv = _num(r.get("rev"))
        roas = round(rv / sp, 2) if sp > 0 else 0.0
        row_s = f"| {r['age']} | {str(r['gender']).title()} | ₹{int(round(sp)):,} | {int(_num(r.get('purch')))} | **{roas:.2f}×** |"
        if roas >= max(2.0, acct_roas * 0.85):
            ag_win.append(row_s)
        else:
            ag_lose.append(row_s)
    reg_win_rows = [f"| {r['region']} | ₹{int(round(_num(r.get('spend')))):,} | {int(_num(r.get('purch')))} | **{_num(r.get('roas')):.2f}×** |" for r in st["regions_win"]]
    reg_lose_rows = [f"| {r['region']} | ₹{int(round(_num(r.get('spend')))):,} | {int(_num(r.get('purch')))} | **{_num(r.get('roas')):.2f}×** |" for r in st["regions_lose"]]
    demographics_md = "\n".join([
        "# Demographics Playbook (Age, Gender & Region)",
        "",
        f"- **Default Launch Demographic**: **{adset.get('gender', 'women').title()}**, ages **{adset.get('age_min', 25)}–{adset.get('age_max', 65)}** (hard limit with Advantage+ Audience OFF).",
        f"- {(ins.get('age_gender') or {}).get('text') or (d.get('why') or {}).get('age_gender') or ''}",
        "",
        "## What Worked: Winning Age × Gender Segments (Last 12m)",
        *(["| Age | Gender | Spend | Purchases | ROAS |", "|---|---|---:|---:|---:|", *ag_win[:8]] if ag_win else ["- Concentrate prospecting on core converting age brackets (25–54)."]),
        "",
        "## What Didn't Work: Low-ROAS / Bleeding Segments",
        *(["| Age | Gender | Spend | Purchases | ROAS |", "|---|---|---:|---:|---:|", *ag_lose[-6:]] if ag_lose else ["- Exclude low-intent brackets (e.g. 18–24) unless running a dedicated youth/entry-price offer."]),
        "",
        "## Top vs Weakest Regions (Last 12m)",
        *(["| Winning Region | Spend | Purchases | ROAS |", "|---|---:|---:|---:|", *reg_win_rows] if reg_win_rows else []),
        "",
        *(["| Weakest Region (Watch / Exclude) | Spend | Purchases | ROAS |", "|---|---:|---:|---:|", *reg_lose_rows] if reg_lose_rows else []),
    ])

    # 7. Placements Playbook
    pl_win_rows = [f"| {r['publisher_platform']}:{r['platform_position']} | ₹{int(round(_num(r.get('spend')))):,} | {int(_num(r.get('purch')))} | **{_num(r.get('roas')):.2f}×** |" for r in st["placements_win"]]
    pl_lose_rows = [f"| {r['publisher_platform']}:{r['platform_position']} | ₹{int(round(_num(r.get('spend')))):,} | {int(_num(r.get('purch')))} | **{_num(r.get('roas')):.2f}×** |" for r in st["placements_lose"]]
    losing = data.get("placements_losing") or []
    lose_lines = [f"- **{x['placement']}**: {x.get('why')}" for x in losing[:5]]
    placements_md = "\n".join([
        "# Placements Playbook",
        "",
        f"- {(ins.get('placements') or {}).get('text') or 'Use manual placements matched to creative aspect ratio; never leave Advantage+ Placements unrestricted.'}",
        "",
        "## What Worked: Winning Placements (Last 12m)",
        *(["| Placement | Spend | Purchases | ROAS |", "|---|---:|---:|---:|", *pl_win_rows] if pl_win_rows else ["- Keep Instagram Feed, Facebook Feed, Instagram Explore & Reels/Stories (for 9:16 only)."]),
        "",
        "## What Didn't Work: Bleeding Placements (Exclude)",
        *(["| Placement | Spend | Purchases | ROAS |", "|---|---:|---:|---:|", *pl_lose_rows] if pl_lose_rows else []),
        *lose_lines,
        "",
        "## Permanently Excluded Placements",
        "- Audience Network, Messenger, Threads, WhatsApp Status, Right Column, Search, In-Stream Video, Reels Overlay, Notifications.",
    ])

    # 8. Enhancements & Brand Guardrails Playbook (with empirical ON vs OFF ROAS proof!)
    preset = launch_defaults.load(root)
    enh_off = list(preset.get("creative_enhancements", {}).get("opt_out") or [])
    enh_rows = [f"| `{e}` | **OPT_OUT (OFF)** | Protects brand typography, framing, music & exact copy |" for e in enh_off]
    imp_rows = []
    roas_off = roas_on = None
    for r in st["enhancements_impact"]:
        sp = _num(r.get("spend"))
        rv = _num(r.get("rev"))
        roas = round(rv / sp, 2) if sp > 0 else 0.0
        if "OFF" in str(r.get("label")):
            roas_off = roas
        else:
            roas_on = roas
        imp_rows.append(f"| {r['label']} | {int(_num(r.get('n_ads')))} | ₹{int(round(sp)):,} | {int(_num(r.get('purch')))} | **{roas:.2f}×** |")
    imp_verdict = (
        f"**Empirical Verdict**: Turning Meta Advantage+ Creative Enhancements **ON hurt ROAS by {round((roas_off - roas_on) * 100 / roas_off)}%** ({roas_on:.2f}× ON vs **{roas_off:.2f}× OFF**). Keeping all {len(enh_off)} enhancements locked OFF is proven by this brand's own data."
        if (roas_off and roas_on and roas_off > roas_on) else
        f"**Empirical Verdict**: Enhancements OFF averaged {roas_off:.2f}× vs ON {roas_on:.2f}× — keep brand-distorting enhancements locked OFF unless explicitly A/B tested."
        if (roas_off and roas_on) else
        f"All **{len(enh_off)} Meta Advantage+ Creative enhancements & auto-translations are LOCKED OFF** on every ad created through Autonomous Launch."
    )
    enhancements_md = "\n".join([
        "# Meta Enhancements & Guardrails Playbook",
        "",
        f"> {imp_verdict}",
        "",
        "## Did Meta Creative Enhancements Help or Hurt? (Brand Account Proof)",
        *(["| Setting | Ads | Total Spend | Purchases | ROAS |", "|---|---:|---:|---:|---:|", *imp_rows]
          if imp_rows else ["- No historical Advantage+ Creative enhancement split recorded yet; keep enhancements OFF by default."]),
        "",
        "## Why Enhancements Are Turned Off",
        "- Prevents Meta from auto-translating copy, overlaying stock music, distorting colour/brightness, cropping jewellery/product framing, or rewriting headlines off-brand.",
        "- Keeps A/B creative & copy tests scientifically clean so performance deltas reflect our actual assets.",
        "",
        "## Locked `degrees_of_freedom_spec` Toggles",
        *(["| Meta Enhancement Key | Default | Reason |", "|---|---|---|", *enh_rows] if enh_rows else ["- All Advantage+ creative enhancements set to `OPT_OUT`."]),
    ])

    # 9. What Worked vs What Didn't Work (Post-Mortems & Anti-Patterns)
    win_tbl = [
        f"| {(w.get('ad_name') or 'Ad')[:38]} | {(w.get('talent') or w.get('format') or '—').replace('_',' ')} | ₹{int(w.get('spend') or 0):,} | **{w.get('roas')}×** | {(w.get('headline') or w.get('primary_text','')[:50]).replace('|','/')} |"
        for w in winners[:8]
    ]
    lose_tbl = [
        f"| {(w.get('ad_name') or 'Ad')[:38]} | {(w.get('talent') or w.get('format') or '—').replace('_',' ')} | ₹{int(w.get('spend') or 0):,} | **{w.get('roas')}×** | {(w.get('headline') or w.get('primary_text','')[:50]).replace('|','/')} |"
        for w in losers[:8]
    ]
    learnings_md = "\n".join([
        "# What Worked vs What Didn't Work (Account Learnings)",
        "",
        "> Autonomous Launch reads BOTH lists before drafting any campaign: it models the **Winners** and explicitly avoids repeating the **Flops**.",
        "",
        "## Top Winning Ads (Repeat & Iterate)",
        *(["| Ad Name | Archetype / Format | Spend | ROAS | Headline / Hook |", "|---|---|---:|---:|---|", *win_tbl] if win_tbl else ["- No sufficient spend winners yet."]),
        "",
        "## Biggest Spend Bleeders / Flops (Avoid Repeating)",
        *(["| Ad Name | Archetype / Format | Spend | ROAS | Headline / Hook |", "|---|---|---:|---:|---|", *lose_tbl] if lose_tbl else ["- No high-spend flops detected yet."]),
        "",
        "## Operational Anti-Patterns",
        "- Never dump 9:16 vertical videos into Feed placements or 1:1 statics into Reels-only ad sets.",
        "- Never run prospecting without past-buyer exclusions or with Meta auto-enhancements/translations ON.",
        "- Avoid generic lifestyle filler headlines with zero proof, product specificity, or offer clarity.",
    ])

    # 10. Live Website, Promos, Site Map & UTM Convention
    offers = site.get("offers") or []
    trust = site.get("trust_signals") or []
    pages = site.get("pages") or []
    utm_tpl = str(site.get("utm_template") or DEFAULT_UTM_TEMPLATE)
    cal_lines = [
        f"- **{r['event_name']}** ({str(r.get('start_date',''))[:10]} → {str(r.get('end_date',''))[:10]})" + (f" · {r['discount_pct']}% off" if r.get("discount_pct") else "")
        for r in st["sales_cal"]
    ]
    page_rows = [
        f"| {p.get('title', 'Page')} | `{p.get('url', '')}` | {p.get('source', '').replace('_', ' ')} | "
        + (f"₹{int(round(_num(p.get('spend')))):,}" if _num(p.get("spend")) > 0 else "—")
        + " | "
        + (f"**{_num(p.get('roas')):.2f}×**" if _num(p.get("roas")) > 0 else "—")
        + " |"
        for p in pages[:18]
    ]
    live_md = "\n".join([
        "# Live Website, Promos, Site Map & UTMs",
        "",
        f"- **Website**: {site.get('url') or 'Not set'}",
        f"- **Indexed Site Catalog**: **{site.get('pages_total') or len(pages):,}** total pages "
        + (f"({site.get('collections_count', 0):,} collections & winners + {site.get('products_count', 0):,} product SKUs)" if site.get("products_count") else "")
        + " — used to auto-route every creative to its exact matching collection or SKU page",
        f"- **Active Meta UTM Template**: `{utm_tpl}`",
        f"- **Synced**: {site.get('synced_at') or 'Never'}",
        "",
        "## Active Website Promos & Seasonal Framing",
        *([f"- {o}" for o in offers] or ["- No explicit sale banner detected on homepage right now; use evergreen positioning."]),
        "",
        "## Indexed Site Pages & Historical Landing Page Performance",
        *(["| Page | URL | Source | Spend | ROAS |", "|---|---|---|---:|---:|", *page_rows]
          if page_rows else ["- Sync website URL above to index collection and product landing pages."]),
        "",
        "## Sales Calendar (Active & Upcoming 60d)",
        *(cal_lines or ["- No scheduled events in sales calendar for the next 60 days."]),
        "",
        "## Verified Brand Trust Propositions",
        *([f"- {t}" for t in trust] or ["- Keep trust claims grounded in confirmed website policies."]),
        "",
        "## Active / Recent 60-Day Campaign Themes",
        *([f"- {c}" for c in recent_camps] or ["- No active campaigns in the last 60 days."]),
    ])

    return {
        "ad_copy": ad_copy_md,
        "creative_archetypes": archetypes_md,
        "creative_formats": creative_md,
        "campaign_structure": structure_md,
        "optimization_goal": optimization_goal_md,
        "launch_placement": launch_placement_md,
        "audiences": audiences_md,
        "demographics": demographics_md,
        "placements": placements_md,
        "enhancements": enhancements_md,
        "learnings": learnings_md,
        "live_context": live_md,
    }


def recommend_optimization_goal(
    root: Path,
    *,
    audience: str = "broad",
    fmt: str = "video",
    stage: str = "TOF",
    optimize_for: str = "roas",
) -> dict:
    """Data-backed recommendation between Meta's VALUE (Maximise value of conversions) and
    OFFSITE_CONVERSIONS (Maximise number of conversions) using the brand's own format × audience × stage history."""
    st = _warehouse_playbook_stats(Path(root))
    fmt_l = str(fmt or "video").lower()
    aud_l = str(audience or "broad").lower()
    stg_l = str(stage or "TOF").upper()

    def _pair(rows: list[dict], target: str) -> tuple[dict | None, dict | None]:
        v = c = None
        for r in rows:
            sl = str(r.get("slice") or "").lower()
            if sl == target or target in sl:
                sp, rv, pu = _num(r.get("spend")), _num(r.get("rev")), _num(r.get("purch"))
                d = {"roas": round(rv / sp, 2) if sp > 0 else 0.0, "aov": int(round(rv / pu)) if pu > 0 else 0, "spend": sp}
                if r.get("opt") == "VALUE" and (v is None or sp > v["spend"]):
                    v = d
                elif r.get("opt") == "OFFSITE_CONVERSIONS" and (c is None or sp > c["spend"]):
                    c = d
        return v, c

    # 1. Check format-level proof first (strongest separator on Meta — e.g. Video VALUE vs Carousel/Catalogue CONVERSIONS)
    fv, fc = _pair(st["opt_by_format"], fmt_l)
    av, ac = _pair(st["opt_by_audience"], aud_l)
    ov_v = next((r for r in st["opt_overall"] if r.get("opt") == "VALUE"), None)
    ov_c = next((r for r in st["opt_overall"] if r.get("opt") == "OFFSITE_CONVERSIONS"), None)

    goal = "VALUE"
    reason = "Maximise value of conversions (VALUE) prioritizes higher-value buyers."
    evidence = {}

    if fv and fc:
        evidence["format"] = {"format": fmt_l, "VALUE": fv, "OFFSITE_CONVERSIONS": fc}
        # If carousel/catalogue strongly favors OFFSITE_CONVERSIONS, honor that unless GP/order explicitly demands VALUE and VALUE isn't disastrous
        if fc["roas"] > fv["roas"] * 1.15:
            goal = "OFFSITE_CONVERSIONS"
            reason = (
                f"For {fmt_l.replace('_', ' ')} creatives, Maximise number of conversions averaged {fc['roas']:.2f}× ROAS "
                f"vs {fv['roas']:.2f}× on Maximise value — use Conversions here."
            )
        else:
            goal = "VALUE"
            reason = (
                f"For {fmt_l.replace('_', ' ')} creatives, Maximise value of conversions averaged {fv['roas']:.2f}× ROAS "
                f"(₹{fv['aov']:,} AOV) vs {fc['roas']:.2f}× (₹{fc['aov']:,} AOV) on Max Conversions."
            )
    elif av and ac:
        evidence["audience"] = {"audience": aud_l, "VALUE": av, "OFFSITE_CONVERSIONS": ac}
        if ac["roas"] > av["roas"] * 1.12 and optimize_for != "gp_per_order":
            goal = "OFFSITE_CONVERSIONS"
            reason = (
                f"For {aud_l} audiences, Maximise number of conversions averaged {ac['roas']:.2f}× ROAS "
                f"vs {av['roas']:.2f}× on Maximise value."
            )
        else:
            goal = "VALUE"
            reason = (
                f"For {aud_l} audiences, Maximise value of conversions delivered {av['roas']:.2f}× ROAS "
                f"and ₹{av['aov']:,} AOV vs ₹{ac['aov']:,} AOV on Max Conversions."
            )
    elif ov_v and ov_c:
        vr = round(_num(ov_v["rev"]) / max(1, _num(ov_v["spend"])), 2)
        cr = round(_num(ov_c["rev"]) / max(1, _num(ov_c["spend"])), 2)
        va = int(round(_num(ov_v["rev"]) / max(1, _num(ov_v["purch"]))))
        ca = int(round(_num(ov_c["rev"]) / max(1, _num(ov_c["purch"]))))
        evidence["overall"] = {"VALUE": {"roas": vr, "aov": va}, "OFFSITE_CONVERSIONS": {"roas": cr, "aov": ca}}
        if vr >= cr or optimize_for == "gp_per_order":
            goal = "VALUE"
            reason = f"Account-wide Maximise value averaged {vr:.2f}× ROAS (₹{va:,} AOV) vs {cr:.2f}× (₹{ca:,} AOV) on Max Conversions."
        else:
            goal = "OFFSITE_CONVERSIONS"
            reason = f"Account-wide Maximise number of conversions averaged {cr:.2f}× ROAS vs {vr:.2f}× on Maximise value."

    # Audience caveat when format & audience both have data
    if av and ac and "format" in evidence:
        evidence["audience"] = {"audience": aud_l, "VALUE": av, "OFFSITE_CONVERSIONS": ac}
        if aud_l == "lookalike" and ac["roas"] > av["roas"] * 1.1 and goal == "VALUE" and optimize_for != "gp_per_order":
            goal = "OFFSITE_CONVERSIONS"
            reason = (
                f"Lookalike audiences performed better on Maximise number of conversions ({ac['roas']:.2f}× vs {av['roas']:.2f}× on Value) — switching to Max Conversions."
            )

    return {
        "goal": goal,
        "label": "Maximise value of conversions" if goal == "VALUE" else "Maximise number of conversions",
        "reason": reason,
        "evidence": evidence,
        "slice": {"audience": aud_l, "format": fmt_l, "stage": stg_l},
    }


def existing_vs_new_summary(root: Path) -> dict:
    """Fast structured summary of Existing vs New campaign starvation, uplift & active 7d running campaigns."""
    st = _warehouse_playbook_stats(Path(root))
    ex_row = next((r for r in st["existing_vs_new"] if "Existing" in str(r.get("label"))), None)
    new_row = next((r for r in st["existing_vs_new"] if "New" in str(r.get("label"))), None)
    ex_starve = round(_num(ex_row["starved_under_1k"]) * 100.0 / max(1, _num(ex_row["n_ads"])), 1) if ex_row else None
    ex_med = int(round(_num(ex_row["med_spend"]))) if ex_row else 0
    new_med = int(round(_num(new_row["med_spend"]))) if new_row else 0
    up = st["existing_uplift"][0] if st["existing_uplift"] else None
    sustained_pct = round(_num(up["scaled_and_sustained"]) * 100.0 / max(1, _num(up["n_events"])), 1) if up and _num(up.get("n_events")) > 0 else None
    live = [
        {
            "campaign_id": str(r.get("campaign_id") or ""),
            "name": str(r.get("name") or ""),
            "daily_spend": int(round(_num(r.get("daily_spend")))),
            "spend_7d": int(round(_num(r.get("spend_7d")))),
            "roas_7d": round(_num(r.get("roas_7d")), 2),
        }
        for r in st["live_campaigns"]
    ]
    return {
        "existing_starvation_pct": ex_starve,
        "existing_median_spend": ex_med,
        "new_median_spend": new_med,
        "existing_sustained_scale_pct": sustained_pct,
        "default_mode": "new_campaign" if (ex_starve is None or ex_starve >= 50) else "existing_campaign",
        "running_campaigns": live,
    }


def refresh_if_due(root: Path) -> dict:
    """Auto-build playbooks on client onboarding or when older than auto_refresh_days (never overwrites custom edits)."""
    root = Path(root)
    pdir = _dir(root)
    missing = any(not (pdir / f"{pid}.md").exists() for pid, _, _ in PLAYBOOK_META)
    cfg = load_config(root)
    stale = False
    if cfg.get("last_refreshed_at"):
        try:
            age_d = (datetime.now() - datetime.fromisoformat(str(cfg["last_refreshed_at"]))).days
            stale = age_d >= int(cfg.get("auto_refresh_days") or 7)
        except ValueError:
            stale = True
    else:
        stale = True
    if missing or stale:
        return refresh_all(root, {"use_claude": False, "force": False})
    return {"ok": True, "skipped": True, "reason": "fresh"}


def refresh_all(root: Path, body: dict | None = None) -> dict:
    """Pull Ad Copy Doc + scrape warehouse ad copies + scrape website + regenerate all 6 playbooks."""
    root = Path(root)
    body = body or {}
    cfg = load_config(root)
    if any(body.get(k) is not None for k in ("ad_copy_doc_url", "website_url", "primary_metric", "lookback_mode",
                                             "min_spend", "max_spend", "analysis_min_spend", "require_purchase", "ad_copy_limit")):
        cfg = save_config(root, body)

    doc_res = sync_ad_copy_doc(root, cfg.get("ad_copy_doc_url")) if cfg.get("ad_copy_doc_url") else sync_ad_copy_doc(root, "")
    repo = scrape_ad_copy_repo(root, days_recent=60)
    site = sync_website_context(root, cfg.get("website_url"))
    generated = _build_deterministic_playbooks(root, repo, site, cfg)

    # Optionally synthesize the Ad Copy playbook with the owner's Claude subscription
    claude_used = False
    if body.get("use_claude"):
        doc_p = _dir(root) / "ad_copy_doc.md"
        doc_txt = doc_p.read_text(encoding="utf-8", errors="replace") if doc_p.exists() else ""
        items = repo.get("items") or []
        winners = sorted([x for x in items if (x.get("spend") or 0) >= 3000], key=lambda x: -(x.get("roas") or 0))[:8]
        recent_camps = list(dict.fromkeys(x.get("campaign_name") for x in items if x.get("recent_60d") and x.get("campaign_name")))[:10]
        syn = _claude_synthesize_ad_copy_playbook(root, doc_txt, winners, recent_camps, site)
        if syn:
            generated["ad_copy"] = syn
            claude_used = True

    overwrite_edited = bool(body.get("force", False))
    edited_map = dict(cfg.get("edited") or {})
    written = []
    for pid, md in generated.items():
        p = _dir(root) / f"{pid}.md"
        if p.exists() and edited_map.get(pid) and not overwrite_edited:
            continue
        p.write_text(md, encoding="utf-8")
        edited_map[pid] = False
        written.append(pid)

    now = datetime.now().isoformat(timespec="seconds")
    save_config(root, {"last_refreshed_at": now, "edited": edited_map})
    return {
        "ok": True,
        "refreshed_at": now,
        "written": written,
        "claude_used": claude_used,
        "doc": doc_res,
        "repo_total": repo.get("total", 0),
        "repo_recent_60d": repo.get("recent_60d_count", 0),
        "website_offers": len(site.get("offers") or []),
    }


def ensure_initialized(root: Path) -> None:
    """Auto-build missing playbooks fast on first visit (never spawns Claude silently, preserves edited files)."""
    pdir = _dir(root)
    if any(not (pdir / f"{pid}.md").exists() for pid, _, _ in PLAYBOOK_META):
        refresh_all(root, {"use_claude": False})


def get_bundle(root: Path) -> dict:
    """Return all playbooks, config, staleness, repo summary & top copies for UI and Autonomous Launch."""
    root = Path(root)
    ensure_initialized(root)
    cfg = load_config(root)
    pdir = _dir(root)
    edited_map = cfg.get("edited") or {}
    books = []
    for pid, title, sub in PLAYBOOK_META:
        p = pdir / f"{pid}.md"
        content = p.read_text(encoding="utf-8") if p.exists() else ""
        mtime = datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds") if p.exists() else None
        books.append({
            "id": pid, "title": title, "subtitle": sub, "content": content,
            "edited": bool(edited_map.get(pid)), "updated_at": mtime,
        })
    repo = _read_json(pdir / "ad_copy_repo.json", {"total": 0, "recent_60d_count": 0, "items": []})
    site = _read_json(pdir / "website_context.json", {})
    doc_p = pdir / "ad_copy_doc.md"
    doc_chunks = _doc_chunks(root)

    stale = False
    if cfg.get("last_refreshed_at"):
        try:
            age_d = (datetime.now() - datetime.fromisoformat(str(cfg["last_refreshed_at"]))).days
            stale = age_d >= int(cfg.get("auto_refresh_days") or 7)
        except ValueError:
            pass

    return {
        "config": cfg,
        "stale": stale,
        "playbooks": books,
        "doc": {"exists": doc_p.exists(), "bytes": doc_p.stat().st_size if doc_p.exists() else 0, "chunks": len(doc_chunks)},
        "repo": {
            "total": repo.get("total", 0),
            "recent_60d_count": repo.get("recent_60d_count", 0),
            "scraped_at": repo.get("scraped_at"),
            "top": (repo.get("items") or [])[:24],
        },
        "website": site,
    }


def save_playbook(root: Path, body: dict) -> dict:
    pid = str((body or {}).get("id") or "").strip()
    pid = PLAYBOOK_ALIASES.get(pid, pid)
    if pid not in PLAYBOOK_IDS:
        raise ValueError(f"Unknown playbook id: {pid}")
    content = str((body or {}).get("content") or "")
    if len(content) > 80_000:
        raise ValueError("Playbook content is too large (max 80 KB).")
    p = _dir(root) / f"{pid}.md"
    p.write_text(content, encoding="utf-8")
    cfg = load_config(root)
    edited = dict(cfg.get("edited") or {})
    edited[pid] = True
    save_config(root, {"edited": edited})
    return {"ok": True, "id": pid, "updated_at": datetime.now().isoformat(timespec="seconds"), "edited": True}


def compact_context_for_launch(
    root: Path,
    query: str,
    fmt: str | None = None,
    k_rag: int = 6,
    archetype_hints: dict | None = None,
) -> dict:
    """Compact digest of all 10 playbooks + archetype-matched winning copies + past flops to avoid for Autonomous Launch."""
    ensure_initialized(root)
    pdir = _dir(root)
    books = {}
    for pid, _, _ in PLAYBOOK_META:
        p = pdir / f"{pid}.md"
        if p.exists():
            books[pid] = p.read_text(encoding="utf-8")[:1800]
    rag = retrieve_similar_copies(root, query, fmt=fmt, k=k_rag, archetype_hints=archetype_hints)
    avoid = retrieve_avoid_patterns(root, archetype_hints=archetype_hints, k=4)
    site = _read_json(pdir / "website_context.json", {})
    cfg = load_config(root)
    return {"playbooks": books, "similar_copies": rag, "avoid_patterns": avoid, "website": site, "config": cfg}


# ------------------------------------------------------------------ routes

@route_get("desk/playbooks")
def _r_get_playbooks(root, q, ctx):
    return get_bundle(root)


_r_get_playbooks.nocache = True


@route_post("desk/playbooks/config", role="owner")
def _r_set_config(root, body, ctx):
    cfg = save_config(root, body or {})
    doc_res = None
    if (body or {}).get("ad_copy_doc_url"):
        doc_res = sync_ad_copy_doc(root, cfg["ad_copy_doc_url"])
    site_res = None
    if (body or {}).get("website_url"):
        site_res = sync_website_context(root, cfg["website_url"])
    return {"ok": True, "config": load_config(root), "doc": doc_res, "website": site_res}


@route_post("desk/playbooks/refresh", role="owner")
def _r_refresh(root, body, ctx):
    return refresh_all(root, body or {})


@route_post("desk/playbooks/save", role="owner")
def _r_save(root, body, ctx):
    return save_playbook(root, body or {})


@route_get("desk/playbooks/search")
def _r_search(root, q, ctx):
    query = str((q or {}).get("q") or "")
    fmt = (q or {}).get("format")
    limit = min(20, max(1, int((q or {}).get("limit") or 8)))
    return {"query": query, "items": retrieve_similar_copies(root, query, fmt=fmt, k=limit)}


_r_search.nocache = True
