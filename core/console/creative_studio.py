"""Creative Studio v6: 2-Year Gemini Creative Analyzer, 18 Strategy Ideas, Landing Page Routing (#13),
Reference Winning Creatives, On-Demand Deep Briefs (Settings-Configurable Model), Continuous Replenishment &
1-Click Google Docs Export (see docs/SPEC.md).

Reverse-engineers what creatives a brand should build next from historical ad performance, visual element tags,
demographics, category margins, and all 13 Living Brand Playbooks:
  1. Historical Creative Analysis (statistical visual-element ROAS lifts + Gemini 4 Hydrogen/Neon synthesis)
  2. Generate 18 Diverse Ready-to-Test Creative Campaigns (formats x strategy tracks x funnel stages x LP types,
     each enriched with Playbook #13 landing page routing & matched historical winning reference creatives)
  3. On-Demand Deep Structured Brief Generator (default Claude Opus 5.5 via Claude plan, configurable in Settings -> Models)
  4. 1-Click Google Docs Export (native gdrive CLI upload to Google Docs with rich HTML clipboard fallback)
  5. Continuous Queue Lifecycle & Auto-Replenishment (launch/dismiss -> archive + auto-replace non-duplicate idea)
  6. Closed-Loop Drop-In: drop finished creative(s) or Drive link directly onto a test campaign card -> launches
     Autonomous Launch pre-loaded with 100% of that campaign's strategy & suggested landing page context.

Routes:
  GET  /api/desk/studio/state        latest analysis, active & archived campaigns, LP summary & model choices
  POST /api/desk/studio/analyze      run element ROAS analysis + AI synthesis
  POST /api/desk/studio/generate     generate 18 (configurable 5..20) diverse creative campaigns
  POST /api/desk/studio/brief        generate/cache on-demand structured designer/buyer/copy brief
  POST /api/desk/studio/export_gdoc  export brief to Google Docs (native gdrive CLI or rich HTML fallback)
  POST /api/desk/studio/status       mark campaign launched/dismissed/planned with auto-replenishment
  POST /api/desk/studio/replenish    add 1..5 fresh non-duplicate campaign ideas
  POST /api/desk/studio/attach       drop finished creative(s)/Drive link onto a card -> Autonomous Proposal
"""

from __future__ import annotations

import html as _html
import json
import math
import re
import secrets
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path

from core import models
from core.console import api, launch, launch_studio, playbooks
from core.console.creative_digest import digest as creative_intel_digest
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

ELEMENT_DIMS = [
    ("el_first_frame_face_visible", "First-Frame Face Visible"),
    ("el_talent", "Talent / Subject"),
    ("el_v2_shot_type", "Shot Type"),
    ("el_hook_type", "Hook Type"),
    ("el_angle", "Creative Angle"),
    ("el_production", "Production Style"),
    ("el_v2_shoot_style", "Shoot Style"),
    ("el_proof_type", "Trust / Proof Type"),
    ("el_v2_text_overlay_type", "Text Overlay"),
    ("el_length_bucket", "Length / Format"),
    ("el_v2_colour_mood", "Colour Mood"),
    ("el_v2_lighting", "Lighting"),
    ("el_product_category", "Product Category"),
    ("el_v2_body_area", "Body Area / Framing"),
]

STRATEGY_TRACKS = (
    "Scale Winner",
    "New Angle Test",
    "Landing Page Test",
    "High-AOV / GP Push",
    "Social Proof & Trust",
    "Untapped Gap",
    "Seasonal / Gifting",
)

LP_TYPE_HINTS = ("homepage_general", "category_collection", "product_pdp", "sale_event_lp")

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "our", "are", "was", "were",
    "have", "has", "not", "but", "all", "can", "will", "just", "more", "out", "about", "into", "over",
    "than", "then", "also", "get", "now", "shop", "here", "make", "made", "every", "very", "its",
    "their", "they", "them", "what", "when", "new", "best", "top", "test", "campaign", "creative",
    "general", "brand", "core", "collection", "category", "product", "page", "static", "video",
    "reel", "carousel", "image", "feed", "stories", "broad", "lookalike", "retargeting",
}


def _num(v, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return default if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError):
        return default


def _clean_str(v, max_len: int | None = None) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return ""
    s = str(v).strip()
    if s.lower() in ("nan", "none", "null", "<na>"):
        return ""
    return s[:max_len] if max_len else s


def _clean_url(v) -> str:
    s = _clean_str(v)
    if "|||" in s:
        s = s.split("|||", 1)[0].strip()
    if not s or not re.match(r"^https?://", s, re.I):
        return ""
    return s


def _kw_tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", str(text or "").lower())
    out = set()
    for w in words:
        if len(w) < 3 or w in _STOPWORDS:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def _infer_format_kind(fmt: str, aspect_ratio: str = "") -> str:
    fl = str(fmt or "").lower()
    ar = str(aspect_ratio or "").strip()
    if "carousel" in fl or "multi-sku" in fl or "multi sku" in fl:
        return "carousel"
    if any(k in fl for k in ("video", "reel", "story", "stories", "ugc", "unboxing", "motion", "founder")):
        return "video"
    if any(k in fl for k in ("static", "image", "photo", "graphic", "split", "review", "banner")):
        return "static"
    if ar == "9:16":
        return "video"
    if ar == "1:1":
        return "carousel"
    return "static"


def _norm_strategy_track(raw: str | None, fallback: str = "New Angle Test") -> str:
    s = _clean_str(raw)
    if not s:
        return fallback
    sl = s.lower()
    for t in STRATEGY_TRACKS:
        if sl == t.lower():
            return t
    if "scale" in sl or "winner" in sl:
        return "Scale Winner"
    if "landing" in sl or "pdp" in sl or "page" in sl:
        return "Landing Page Test"
    if "aov" in sl or "gp" in sl or "profit" in sl or "margin" in sl or "bundle" in sl:
        return "High-AOV / GP Push"
    if "social" in sl or "proof" in sl or "trust" in sl or "review" in sl:
        return "Social Proof & Trust"
    if "gap" in sl or "untapped" in sl or "untested" in sl:
        return "Untapped Gap"
    if "season" in sl or "gift" in sl or "festive" in sl or "bfcm" in sl or "sale" in sl:
        return "Seasonal / Gifting"
    if "angle" in sl or "hook" in sl or "new" in sl:
        return "New Angle Test"
    return fallback


def _norm_lp_hint(raw: str | None, scope: str = "") -> str | None:
    s = _clean_str(raw).lower().replace("-", "_").replace(" ", "_")
    if s in LP_TYPE_HINTS:
        return s
    aliases = {
        "homepage": "homepage_general",
        "home": "homepage_general",
        "general": "homepage_general",
        "category": "category_collection",
        "collection": "category_collection",
        "product": "product_pdp",
        "pdp": "product_pdp",
        "sku": "product_pdp",
        "sale": "sale_event_lp",
        "promo": "sale_event_lp",
        "offer": "sale_event_lp",
        "event": "sale_event_lp",
    }
    if s in aliases:
        return aliases[s]
    sc = _clean_str(scope).lower()
    if sc in aliases:
        return aliases[sc]
    return None


def _studio_dir(root: Path) -> Path:
    p = Path(root) / "outputs" / "creative_studio"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _analysis_path(root: Path) -> Path:
    p = Path(root) / "playbooks" / "creative_analysis.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _campaigns_path(root: Path) -> Path:
    return _studio_dir(root) / "campaigns.json"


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


# ------------------------------------------------------------------ Model Routing Helper (Gemini 4 Hydrogen / Neon / Settings)

def _extract_json_obj(text: str) -> dict | None:
    s = str(text or "").strip()
    if not s:
        return None
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I).strip()
    try:
        parsed = json.loads(s)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(s[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
    return None


def _call_analysis_json(
    root: Path,
    prompt_text: str,
    *,
    timeout: int = 75,
    max_tokens: int = 10000,
) -> tuple[dict | None, str]:
    """Call the Settings-configured creative_analysis model (default Gemini 4 Hydrogen/Neon) and return (parsed_dict, model_name)."""
    root = Path(root)
    cfg = models.creative_analysis_choice(root)
    explicit = bool((models._load(root).get("tasks") or {}).get("creative_analysis"))

    def _run_gemini(pref_models: list[str]) -> tuple[dict | None, str]:
        key = launch_studio._gemini_key(root)
        if not key:
            return None, ""
        model_list = list(dict.fromkeys([str(m).strip() for m in pref_models if str(m or "").strip()]))
        meta = launch_studio._gemini_json(
            key,
            [{"text": prompt_text}],
            timeout=timeout,
            max_tokens=max_tokens,
            models=model_list or list(launch_studio.GEMINI_ANALYSIS_MODELS),
            return_meta=True,
        )
        if isinstance(meta, dict):
            if isinstance(meta.get("data"), dict):
                return meta["data"], str(meta.get("model") or (model_list[0] if model_list else ""))
            # Graceful handling if a test monkeypatches _gemini_json to return raw dict directly
            if "data" not in meta:
                return meta, str(model_list[0] if model_list else "")
        return None, ""

    if cfg.get("provider") == "google":
        pref = [cfg.get("model"), *(cfg.get("fallback_models") or []), *launch_studio.GEMINI_ANALYSIS_MODELS]
        return _run_gemini(pref)

    if not explicit:
        # Respect implicit Gemini env/connection key if present; avoid spawning Claude CLI unless explicitly configured
        return _run_gemini(list(launch_studio.GEMINI_ANALYSIS_MODELS))

    res = models.complete(
        root,
        "creative_analysis",
        "Return ONLY valid JSON.",
        prompt_text,
        max_tokens=min(max_tokens, 8000),
        timeout=timeout,
    )
    if res.get("ok") and res.get("text"):
        parsed = _extract_json_obj(res["text"])
        if parsed is not None:
            return parsed, str(res.get("model") or cfg.get("model") or "")
    return None, ""


# ------------------------------------------------------------------ Real Historical Reference Winning Creatives

def _fetch_reference_creatives(root: Path, limit: int = 40) -> list[dict]:
    """Query meta_creatives x meta_daily_insights (LEFT JOIN ad_elements) for top historical winning ads."""
    root = Path(root)
    cfg = playbooks.load_config(root)
    min_sp = max(1000, int(cfg.get("min_spend") or 5000))
    lm = str(cfg.get("lookback_mode") or "all_time")
    lookback_days = None if lm == "all_time" else (730 if lm == "24m" else 365)
    m_date_w = (
        "" if lookback_days is None else
        f"AND TRY_CAST(m.date AS DATE) >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL {int(lookback_days)} DAY FROM main.meta_daily_insights)"
    )

    try:
        con = api._ro(root)
    except Exception:
        return []

    out: list[dict] = []
    try:
        tbls = {
            r[0] for r in con.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }
        if "meta_creatives" not in tbls or "meta_daily_insights" not in tbls:
            return []

        c_cols = {r[0] for r in con.execute("DESCRIBE main.meta_creatives").fetchall()}
        if "ad_id" not in c_cols:
            return []

        e_cols: set[str] = set()
        if "ad_elements" in tbls:
            try:
                e_cols = {r[0] for r in con.execute("DESCRIBE main.ad_elements").fetchall()}
            except Exception:
                e_cols = set()

        def _csel(col: str, alias: str | None = None) -> str:
            al = alias or col
            return f"ANY_VALUE(CAST(c.{col} AS VARCHAR)) AS {al}" if col in c_cols else f"'' AS {al}"

        def _esel(col: str, alias: str) -> str:
            return f"ANY_VALUE(CAST(e.{col} AS VARCHAR)) AS {alias}" if (col in e_cols and "ad_id" in e_cols) else f"'' AS {alias}"

        el_join = "LEFT JOIN main.ad_elements e ON CAST(e.ad_id AS VARCHAR) = CAST(c.ad_id AS VARCHAR)" if ("ad_id" in e_cols) else ""

        rows = con.execute(f"""
            SELECT CAST(c.ad_id AS VARCHAR) AS ad_id,
                   {_csel('ad_name')},
                   {_csel('format')},
                   {_csel('headline')},
                   {_csel('primary_text')},
                   {_csel('destination_url')},
                   {_csel('image_url')},
                   {_csel('thumbnail_url')},
                   {_esel('el_angle', 'angle')},
                   {_esel('el_hook_type', 'hook')},
                   {_esel('el_talent', 'talent')},
                   {_esel('el_product_category', 'product_category')},
                   SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                   SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purchases
            FROM main.meta_creatives c
            JOIN main.meta_daily_insights m ON CAST(m.entity_id AS VARCHAR) = CAST(c.ad_id AS VARCHAR) AND m.level = 'ad'
            {el_join}
            WHERE 1=1 {m_date_w}
            GROUP BY 1
            HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= {min_sp}
               AND SUM(TRY_CAST(m.purchases AS DOUBLE)) >= 1
            ORDER BY (SUM(TRY_CAST(m.purchase_value AS DOUBLE)) / NULLIF(SUM(TRY_CAST(m.spend AS DOUBLE)), 0)) DESC,
                     SUM(TRY_CAST(m.spend AS DOUBLE)) DESC
            LIMIT {max(10, int(limit))}
        """).fetchall()

        cols_out = [
            "ad_id", "ad_name", "format", "headline", "primary_text", "destination_url",
            "image_url", "thumbnail_url", "angle", "hook", "talent", "product_category",
            "spend", "rev", "purchases",
        ]
        for row in rows:
            rec = dict(zip(cols_out, row))
            sp = _num(rec.get("spend"))
            rv = _num(rec.get("rev"))
            pu = int(round(_num(rec.get("purchases"))))
            roas = round(rv / sp, 2) if sp > 0 else 0.0
            if roas <= 0:
                continue
            thumb = _clean_url(rec.get("thumbnail_url"))
            img = _clean_url(rec.get("image_url"))
            out.append({
                "ad_id": _clean_str(rec.get("ad_id"), 64),
                "ad_name": _clean_str(rec.get("ad_name"), 140) or f"Ad {_clean_str(rec.get('ad_id'), 20)}",
                "format": _clean_str(rec.get("format"), 40) or "unknown",
                "headline": _clean_str(rec.get("headline"), 140),
                "primary_text": _clean_str(rec.get("primary_text"), 320),
                "destination_url": _clean_url(rec.get("destination_url")),
                "image_url": img or thumb,
                "thumbnail_url": thumb or img,
                "spend": round(sp, 0),
                "roas": roas,
                "purchases": pu,
                "angle": _clean_str(rec.get("angle"), 60),
                "hook": _clean_str(rec.get("hook"), 60),
                "talent": _clean_str(rec.get("talent"), 60),
                "product_category": _clean_str(rec.get("product_category"), 60),
            })
    except Exception:
        return []
    finally:
        con.close()
    return out


def _match_reference_creatives(pool: list[dict], camp: dict, k: int = 2) -> list[dict]:
    """Match the 1-2 most relevant historical winning ads to a campaign idea by format, category, angle & URL path."""
    if not pool or k <= 0:
        return []

    camp_fk = _clean_str(camp.get("format_kind")) or _infer_format_kind(
        camp.get("format") or "", camp.get("aspect_ratio") or ""
    )
    prod_toks = _kw_tokens(f"{camp.get('category_or_product', '')} {camp.get('title', '')}")
    ang_toks = _kw_tokens(f"{camp.get('angle', '')} {camp.get('one_line_hook', '')} {camp.get('strategy_track', '')}")
    lp = camp.get("suggested_landing_page") if isinstance(camp.get("suggested_landing_page"), dict) else {}
    camp_lp_url = _clean_url(lp.get("url") or camp.get("destination_url"))
    camp_lp_path = playbooks._norm_lp_path(camp_lp_url) if camp_lp_url else ""
    camp_lp_toks = _kw_tokens(camp_lp_path.replace("/", " ").replace("-", " "))

    scored: list[tuple[float, dict, str]] = []
    for ad in pool:
        ad_fk = _infer_format_kind(ad.get("format") or "")
        score = 0.0
        reasons: list[str] = []

        if ad_fk == camp_fk:
            score += 3.0
            reasons.append(f"Same {camp_fk} format")

        ad_prod_toks = _kw_tokens(
            f"{ad.get('ad_name', '')} {ad.get('product_category', '')} {ad.get('headline', '')} "
            f"{str(ad.get('primary_text') or '')[:180]} {ad.get('destination_url', '')}"
        )
        prod_ov = sorted(prod_toks & ad_prod_toks)
        if prod_ov:
            score += min(7.5, len(prod_ov) * 2.5)
            reasons.append(f"Matches {', '.join(prod_ov[:2])}")

        ad_ang_toks = _kw_tokens(
            f"{ad.get('angle', '')} {ad.get('hook', '')} {ad.get('talent', '')} {ad.get('ad_name', '')} {ad.get('headline', '')}"
        )
        ang_ov = sorted(ang_toks & ad_ang_toks)
        if ang_ov:
            score += min(4.0, len(ang_ov) * 2.0)
            lbl = _clean_str(ad.get("angle")) or ang_ov[0]
            reasons.append(f"Similar angle ({lbl.replace('_', ' ')})")

        ad_url = _clean_url(ad.get("destination_url"))
        if camp_lp_path and ad_url:
            ad_path = playbooks._norm_lp_path(ad_url)
            if ad_path == camp_lp_path:
                score += 3.5
                reasons.append("Same landing page")
            elif camp_lp_toks:
                path_ov = camp_lp_toks & _kw_tokens(ad_path.replace("/", " ").replace("-", " "))
                if path_ov:
                    score += 2.0
                    reasons.append("Similar destination")

        roas_v = _num(ad.get("roas"))
        score += min(2.0, roas_v * 0.25)
        if _clean_url(ad.get("thumbnail_url")) or _clean_url(ad.get("image_url")):
            score += 0.4

        why_rel = (
            " · ".join(reasons[:2]) + f" ({roas_v:.2f}× ROAS)"
            if reasons else
            f"Top account winner ({roas_v:.2f}× ROAS on ₹{int(_num(ad.get('spend'))):,})"
        )
        scored.append((score, ad, why_rel))

    scored.sort(key=lambda x: (-x[0], -_num(x[1].get("roas")), -_num(x[1].get("spend"))))

    picked: list[dict] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for _, ad, why_rel in scored:
        aid = _clean_str(ad.get("ad_id"))
        aname = _clean_str(ad.get("ad_name"))
        if aid and aid in seen_ids:
            continue
        if aname and aname.lower() in seen_names and len(scored) > k:
            continue
        seen_ids.add(aid)
        if aname:
            seen_names.add(aname.lower())
        thumb = _clean_url(ad.get("thumbnail_url"))
        img = _clean_url(ad.get("image_url"))
        picked.append({
            "ad_id": aid,
            "ad_name": aname,
            "format": _clean_str(ad.get("format"), 40),
            "roas": round(_num(ad.get("roas")), 2),
            "spend": round(_num(ad.get("spend")), 0),
            "purchases": int(round(_num(ad.get("purchases")))),
            "headline": _clean_str(ad.get("headline"), 140),
            "thumbnail_url": thumb,
            "image_url": img or thumb,
            "destination_url": _clean_url(ad.get("destination_url")),
            "why_relevant": _clean_str(why_rel, 180),
        })
        if len(picked) >= k:
            break
    return picked


# ------------------------------------------------------------------ 1. Statistical 2-Year Element Lift + Gemini Analysis

def _compute_element_lifts(root: Path, lookback_days: int | None = None, cfg: dict | None = None) -> dict:
    """Compute element-level ROAS lift vs baseline honoring brand Playbook filters (all-time visual tags >= min_spend,
    winning ad analysis >= analysis_min_spend & >=1 purchase when toggled ON)."""
    cfg = cfg or playbooks.load_config(root)
    lm = str(cfg.get("lookback_mode") or "all_time")
    if lookback_days is None:
        lookback_days = None if lm == "all_time" else (730 if lm == "24m" else 365)
    min_sp = max(1000, int(cfg.get("min_spend") or 5000))
    an_min_sp = max(1000, int(cfg.get("analysis_min_spend") or 10000))
    max_sp = cfg.get("max_spend")
    req_purch = bool(cfg.get("require_purchase", True))

    date_w = (
        "" if lookback_days is None else
        f"AND TRY_CAST(date AS DATE) >= (SELECT MAX(TRY_CAST(date AS DATE)) - INTERVAL {int(lookback_days)} DAY FROM main.meta_daily_insights)"
    )
    m_date_w = date_w.replace("TRY_CAST(date", "TRY_CAST(m.date")
    max_sp_h = f" AND SUM(TRY_CAST(m.spend AS DOUBLE)) <= {int(max_sp)}" if max_sp else ""
    purch_h = " AND SUM(TRY_CAST(m.purchases AS DOUBLE)) >= 1" if req_purch else ""

    out = {
        "lookback_mode": lm,
        "lookback_days": lookback_days,
        "filters": {"min_spend": min_sp, "analysis_min_spend": an_min_sp, "max_spend": max_sp, "require_purchase": req_purch},
        "baseline_roas": 0.0,
        "total_ads_analyzed": 0,
        "total_spend": 0.0,
        "boosters": [],
        "killers": [],
        "top_ads": [],
        "flop_ads": [],
    }
    try:
        con = api._ro(root)
    except Exception:
        return out

    try:
        base_row = con.execute(f"""
            SELECT COUNT(DISTINCT entity_id) AS n_ads,
                   SUM(TRY_CAST(spend AS DOUBLE)) AS spend,
                   SUM(TRY_CAST(purchase_value AS DOUBLE)) AS rev
            FROM main.meta_daily_insights
            WHERE level = 'ad' AND TRY_CAST(spend AS DOUBLE) > 0
              {date_w}
        """).fetchone()
        if base_row and _num(base_row[1]) > 0:
            out["total_ads_analyzed"] = int(_num(base_row[0]))
            out["total_spend"] = round(_num(base_row[1]), 0)
            out["baseline_roas"] = round(_num(base_row[2]) / _num(base_row[1]), 2)
        base_roas = out["baseline_roas"] or 2.5

        existing_cols = set()
        try:
            existing_cols = {r[0] for r in con.execute("DESCRIBE main.ad_elements").fetchall()}
        except Exception:
            pass

        lifts = []
        for col, dim_label in ELEMENT_DIMS:
            if col not in existing_cols:
                continue
            try:
                rows = con.execute(f"""
                    WITH per_ad AS (
                        SELECT e.ad_id, ANY_VALUE(CAST(e.{col} AS VARCHAR)) AS val,
                               SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                               SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                               SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
                        FROM main.ad_elements e
                        JOIN main.meta_daily_insights m ON m.entity_id = e.ad_id AND m.level = 'ad'
                        WHERE e.{col} IS NOT NULL {m_date_w}
                        GROUP BY 1
                        HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= {min_sp}{max_sp_h}{purch_h}
                    )
                    SELECT val, COUNT(*) AS n_ads, SUM(spend) AS spend, SUM(rev) AS rev, SUM(purch) AS purch
                    FROM per_ad
                    GROUP BY 1
                    HAVING SUM(spend) >= {max(8000, min_sp)} AND COUNT(*) >= 3
                """).fetchall()
            except Exception:
                continue
            for val, n_ads, sp, rv, pu in rows:
                sval = _clean_str(val)
                if not sval or sval.lower() == "unknown":
                    continue
                spf, rvf = _num(sp), _num(rv)
                roas = round(rvf / spf, 2) if spf > 0 else 0.0
                lift_pct = round((roas - base_roas) * 100.0 / max(0.5, base_roas), 1)
                lifts.append({
                    "dimension": dim_label,
                    "column": col,
                    "value": sval.replace("_", " "),
                    "n_ads": int(_num(n_ads)),
                    "spend": round(spf, 0),
                    "purchases": int(_num(pu)),
                    "roas": roas,
                    "lift_pct": lift_pct,
                })

        lifts.sort(key=lambda x: -x["lift_pct"])
        out["boosters"] = [x for x in lifts if x["lift_pct"] >= 5][:12]
        out["killers"] = sorted([x for x in lifts if x["lift_pct"] <= -10], key=lambda x: x["lift_pct"])[:10]

        try:
            el_sel = (
                ", ANY_VALUE(e.el_talent) AS talent, ANY_VALUE(e.el_hook_type) AS hook, "
                "ANY_VALUE(e.el_angle) AS angle, ANY_VALUE(e.el_v2_shot_type) AS shot"
                if existing_cols else
                ", '' AS talent, '' AS hook, '' AS angle, '' AS shot"
            )
            el_join = "LEFT JOIN main.ad_elements e ON e.ad_id = c.ad_id" if existing_cols else ""
            ad_rows = con.execute(f"""
                SELECT c.ad_name, c.format, c.headline, LEFT(c.primary_text, 200) AS excerpt
                       {el_sel},
                       SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                       SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS rev,
                       SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purch
                FROM main.meta_creatives c
                JOIN main.meta_daily_insights m ON m.entity_id = c.ad_id AND m.level = 'ad'
                {el_join}
                WHERE 1=1 {m_date_w}
                GROUP BY 1, 2, 3, 4
                HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= {an_min_sp}{max_sp_h}
            """).df().to_dict("records")
            for r in ad_rows:
                sp, rv = _num(r.get("spend")), _num(r.get("rev"))
                r["spend"] = round(sp, 0)
                r["roas"] = round(rv / sp, 2) if sp > 0 else 0.0
                r["purchases"] = int(_num(r.get("purch")))
                for k in ("ad_name", "format", "headline", "excerpt", "talent", "hook", "angle", "shot"):
                    r[k] = _clean_str(r.get(k))
            win_pool = [r for r in ad_rows if (r["purchases"] >= 1 if req_purch else True)]
            out["top_ads"] = sorted(win_pool, key=lambda x: -x["roas"])[:14]
            out["flop_ads"] = sorted(ad_rows, key=lambda x: (x["roas"], -x["spend"]))[:10]
        except Exception:
            pass
    finally:
        con.close()
    return out


def analyze_historical_creatives(root: Path, body: dict | None = None) -> dict:
    """Run all-time (or configured window) creative element ROAS analysis + Gemini 4 Hydrogen/Neon synthesis."""
    root = Path(root)
    body = body or {}
    cfg = playbooks.load_config(root)
    req_days = body.get("lookback_days")
    lookback_days = max(90, min(1825, int(req_days))) if req_days not in (None, "", 0) else None
    stats = _compute_element_lifts(root, lookback_days=lookback_days, cfg=cfg)
    pb_bundle = playbooks.get_bundle(root)
    books = {b["id"]: b["content"][:1400] for b in (pb_bundle.get("playbooks") or [])}
    lp_summary = playbooks.landing_page_summary(root)
    ci_digest = creative_intel_digest(root)

    prompt = (
        "You are a world-class D2C Creative Strategist & Performance Media Buyer analyzing 1–2 years of real Meta ad data.\n"
        "Return ONLY valid JSON with these exact keys:\n"
        "- executive_summary: 2 crisp plain-English sentences summarizing what actually drives ROAS & profit in this account vs what burns spend.\n"
        "- must_include_elements: array of 6 concise objects [{element, why_it_lifts_roas, proof}] grounded strictly in the boosters data.\n"
        "- avoid_elements: array of 5 concise objects [{element, why_it_hurts, proof}] grounded strictly in the killers & flops data.\n"
        "- customer_avatars: array of 3 distinct buyer personas [{name, demographics (age/gender/geo), psychographics (values, lifestyle, mindset), core_desire, main_objection, best_categories, best_formats}].\n"
        "- category_opportunities: array of 5 objects [{scope ('category'|'product'|'general'), target, rationale, suggested_angle}].\n"
        "Be hyper-specific to this brand's real numbers, landing pages, and products — zero generic marketing platitudes.\n"
        "When creative_intel_gemini is present, ground must_include_elements and avoid_elements first in its library_ads "
        "(Gemini's hook, angle, talent and script labels next to each ad's hook rate, CPA and ROAS) and its regression traits; "
        "say 'test' rather than 'proven' when a trait is not a discovery or rests on fewer than 3 ads."
    )
    ctx_blob = json.dumps({
        "baseline_roas": stats["baseline_roas"],
        "total_ads_analyzed": stats["total_ads_analyzed"],
        "total_spend": stats["total_spend"],
        "roas_boosters": stats["boosters"][:10],
        "roas_killers": stats["killers"][:8],
        "top_winning_ads": stats["top_ads"][:10],
        "worst_flop_ads": stats["flop_ads"][:8],
        "creative_intel_gemini": ci_digest,
        "landing_pages_summary": lp_summary.get("summary_line", ""),
        "landing_pages_by_type": lp_summary.get("by_type", [])[:6],
        "demographics_playbook": books.get("demographics", ""),
        "campaign_structure_and_margins": books.get("campaign_structure", ""),
        "live_website_and_offers": books.get("live_context", ""),
    }, ensure_ascii=False)
    ai_syn, analysis_model = _call_analysis_json(
        root, prompt + "\n\nDATA:\n" + ctx_blob, timeout=65, max_tokens=4200
    )

    if not isinstance(ai_syn, dict) or not ai_syn.get("customer_avatars"):
        analysis_model = ""
        ai_syn = {
            "executive_summary": (
                f"Analyzed {stats['total_ads_analyzed']} ads across ₹{int(stats['total_spend']):,} spend (baseline {stats['baseline_roas']}× ROAS). "
                "Lead with proven top-lift visual elements, proven landing page destinations, and converting demographics while cutting low-ROAS placements and Meta enhancements."
            ),
            "must_include_elements": [
                {"element": f"{b['dimension']}: {b['value']}", "why_it_lifts_roas": f"{b['roas']}× ROAS (+{b['lift_pct']}% vs baseline)", "proof": f"{b['n_ads']} ads · ₹{int(b['spend']):,}"}
                for b in stats["boosters"][:6]
            ],
            "avoid_elements": [
                {"element": f"{k['dimension']}: {k['value']}", "why_it_hurts": f"{k['roas']}× ROAS ({k['lift_pct']}% vs baseline)", "proof": f"{k['n_ads']} ads · ₹{int(k['spend']):,}"}
                for k in stats["killers"][:5]
            ],
            "customer_avatars": [
                {
                    "name": "Core Repeat-Value Buyer (35–54)",
                    "demographics": "Primary converting segment ages 35–54, top metro & tier-1 cities",
                    "psychographics": "Values verified quality, everyday utility, and clear craftsmanship proof over loud hype.",
                    "core_desire": "Invest in reliable, high-craft products used on repeat with full confidence.",
                    "main_objection": "Hesitation buying higher-ticket items online without inspecting quality in person.",
                    "best_categories": "Core bestsellers & everyday staples",
                    "best_formats": "Static Image (4:5) + Founder / Trust Video (9:16)",
                },
                {
                    "name": "Occasion & Gifting Shopper (25–44)",
                    "demographics": "Ages 25–44, broad high-intent national reach",
                    "psychographics": "Motivated by seasonal events, gifting moments, and authentic social proof from real buyers.",
                    "core_desire": "Curated standout picks with timely delivery and hassle-free exchange.",
                    "main_objection": "Worry about fit/selection, exchange ease, or missing the best value offer.",
                    "best_categories": "Gifting sets, occasion highlights & bundles",
                    "best_formats": "Carousel (1:1) + Review / Offer Static (4:5)",
                },
                {
                    "name": "High-Intent Returning Browser (28–54)",
                    "demographics": "Engaged site visitors, cart abandoners & social engagers ages 28–54",
                    "psychographics": "Already likes the brand aesthetic; needs one concrete reassurance or offer nudge to check out.",
                    "core_desire": "Clear proof of durability, fast shipping, and risk-free returns before purchasing.",
                    "main_objection": "Price justification or lingering doubt about product scale/quality.",
                    "best_categories": "Viewed hero SKUs & top-selling collections",
                    "best_formats": "Review Static (4:5) + Close-Up Product Demo Reel (9:16)",
                },
            ],
            "category_opportunities": [
                {"scope": "general", "target": "Brand Trust + Best-Sellers", "rationale": "Highest conversion volume & repeat proof.", "suggested_angle": "trust_proof"},
            ],
            "ai": False,
        }
    else:
        ai_syn["ai"] = True

    result = {
        "analyzed_at": datetime.now().isoformat(timespec="seconds"),
        "lookback_days": lookback_days,
        "analysis_model": analysis_model or None,
        "stats": {
            "baseline_roas": stats["baseline_roas"],
            "total_ads_analyzed": stats["total_ads_analyzed"],
            "total_spend": stats["total_spend"],
            "boosters": stats["boosters"],
            "killers": stats["killers"],
            "top_ads": stats["top_ads"][:10],
            "flop_ads": stats["flop_ads"][:8],
        },
        "synthesis": ai_syn,
        "creative_intel": ci_digest,
    }
    _write_json(_analysis_path(root), result)
    return result


# ------------------------------------------------------------------ 2. Generate 18 Diverse Creative Test Campaigns

def _brand_category_slots(root: Path, analysis: dict, lp_summary: dict) -> list[str]:
    """Pull real category / collection / product labels from the brand's own website, LP history, and analysis (zero hardcoding)."""
    slots: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        s = _clean_str(val, 60)
        if not s or len(s) < 3 or s.lower() in ("homepage", "home", "general", "search", "cart"):
            return
        k = s.lower()
        if k not in seen:
            seen.add(k)
            slots.append(s)

    for opp in ((analysis.get("synthesis") or {}).get("category_opportunities") or []):
        if isinstance(opp, dict):
            _add(opp.get("target") or "")

    for u in (lp_summary.get("top_urls") or []):
        if isinstance(u, dict) and u.get("lp_type") in ("category_collection", "product_pdp"):
            _add(playbooks._url_slug_title(str(u.get("url") or "")))

    site = _read_json(Path(root) / "playbooks" / "website_context.json", {})
    for cat in (site.get("categories") or [])[:15]:
        _add(str(cat))
    for pg in (site.get("pages") or [])[:20]:
        if isinstance(pg, dict) and pg.get("source") != "homepage":
            _add(pg.get("title") or "")

    defaults = [
        "Core Bestsellers",
        "Hero Flagship Product",
        "High-Margin Collection",
        "Everyday Essentials",
        "Gifting & Bundles",
        "New Arrivals",
        "Signature Collection",
        "Occasion Highlights",
    ]
    for d in defaults:
        _add(d)
    return slots


def _default_visual_direction(format_kind: str, title: str, cat: str, angle: str) -> str:
    if format_kind == "video":
        return (
            f"Flexible 15–25s vertical 9:16 shoot for {cat}: open on an immediate visual hook ({angle.lower()}), "
            "cut to natural-light close-up product use/texture, layer clean trust proof, and end with a crisp brand CTA frame. "
            "Keep pacing brisk (2–3s cuts) and let talent speak naturally."
        )
    if format_kind == "carousel":
        return (
            f"4–5 card 1:1 square carousel showcasing {cat} through {angle.lower()}: Card 1 hooks with the strongest hero visual, "
            "Cards 2–4 highlight individual picks/benefits with consistent framing, and Card 5 closes with trust proof + shop CTA."
        )
    return (
        f"Clean 4:5 scroll-stopping static layout for {cat} ({angle.lower()}): single unmistakable hero focal point filling 60%+ of frame, "
        "scannable 4–6 word headline in top safe zone, subtle trust/benefit badge, and uncluttered background."
    )


def _deterministic_blueprints(
    root: Path,
    analysis: dict,
    evn: dict,
    lp_summary: dict,
    base_budget: int,
    *,
    objective: str = "roas",
    focus_note: str = "",
) -> list[dict]:
    """24 diverse, brand-agnostic campaign strategy blueprints covering all formats, tracks, stages & LP types."""
    def_mode = evn.get("default_mode") or "new_campaign"
    running = evn.get("running_campaigns") or []
    top_run = running[0].get("name") if (running and def_mode == "existing_campaign") else (running[0].get("name") if running else None)
    boosters = [
        f"{b['dimension']}: {b['value']} ({b['roas']}×)"
        for b in ((analysis.get("stats") or {}).get("boosters") or [])[:4]
    ] or ["Clear product visibility in frame 1", "Verified customer trust proof", "Crisp benefit-led headline", "Clean natural lighting"]
    killers = [
        f"{k['dimension']}: {k['value']}"
        for k in ((analysis.get("stats") or {}).get("killers") or [])[:3]
    ] or ["Meta Advantage+ auto-enhancements", "Cluttered text-heavy frames", "Low-intent 18–24 broad traffic"]
    avatars = (analysis.get("synthesis") or {}).get("customer_avatars") or [
        {
            "name": "Core Value Buyer (35–54)",
            "age_range": "35-54",
            "gender": "all",
            "regions": "Top converting metros",
            "psychographics": "Values verified quality, reliability, and clear craftsmanship proof.",
            "core_desire": "High-trust everyday essentials worn/used on repeat",
            "key_objection": "Confidence buying premium items online without touching first",
        }
    ]
    cats = _brand_category_slots(root, analysis, lp_summary)

    def _c(i: int) -> str:
        return cats[i % len(cats)]

    def _mode(pref: str) -> tuple[str, str | None]:
        if pref == "existing_campaign" and top_run:
            return "existing_campaign", top_run
        return def_mode, (top_run if def_mode == "existing_campaign" else None)

    note_suffix = f" Tailored for buyer note: {focus_note[:80]}." if focus_note else ""
    hi_bud = int(round(base_budget * 1.2 / 500) * 500)
    test_bud = max(1500, int(round(base_budget * 0.8 / 500) * 500))

    # (title, track, scope, cat, stage, aud, mode_pref, bl, bud, fmt, ar, pls, angle, lp_hint, hook_line)
    specs = [
        ("Hero Bestseller Craft Macro Static", "Scale Winner", "category", _c(0), "TOF", "broad", "default", "CBO", hi_bud,
         "Static Image (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Product Macro + Trust Proof", "category_collection",
         f"Scale your proven {_c(0)} winner with an unmistakable 4:5 close-up and trust proof."),
        ("Founder Story & Trust Explainer Reel", "Scale Winner", "general", "General Brand Trust", "TOF", "broad", "default", "ABO", base_budget,
         "UGC / Founder Video (9:16 Reels/Stories)", "9:16", ["Instagram Reels", "Instagram Stories", "Facebook Reels"],
         "Founder Talking Head + Proof", "homepage_general",
         "Humanize the brand in 3 seconds with a direct founder why-we-built-this hook to the Homepage."),
        ("Direct Product PDP Hero Spotlight Reel", "Landing Page Test", "product", _c(1), "TOF", "broad", "new_campaign", "ABO", test_bud,
         "Close-up Product Craft / Unboxing Reel (9:16)", "9:16", ["Instagram Reels", "Instagram Stories"],
         "Single-SKU Unboxing & Detail", "product_pdp",
         f"Controlled Playbook #13 PDP test: route high-intent {_c(1)} reel clicks directly to its SKU page."),
        ("Verified Customer Review Proof Static", "Social Proof & Trust", "category", _c(2), "BOF", "retargeting", "existing_campaign", "CBO", test_bud,
         "Review / Social Proof Static (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed"],
         "Real Customer Quote + Star Rating", "category_collection",
         "Convert warm browsers by pairing a real 5-star buyer quote with a clean product cutout."),
        ("Multi-SKU Styling & Gifting Carousel", "Seasonal / Gifting", "category", _c(4), "TOF", "broad", "default", "CBO", base_budget,
         "Multi-SKU Styling / Gifting Carousel (1:1 Feed)", "1:1", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Curated Gifting & Multi-Pick Showcase", "category_collection",
         "Let shoppers swipe across 5 curated gift-ready picks with concise per-card benefits."),
        ("Us vs Ordinary Benefit Split Static", "New Angle Test", "category", _c(0), "TOF", "lookalike", "new_campaign", "ABO", base_budget,
         "Comparison / Benefit Split Static (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Side-by-Side Value & Quality Split", "homepage_general",
         "Instantly answer 'why pay for quality?' with a crisp two-column comparison graphic."),
        ("High-AOV Flagship Bundle Push Carousel", "High-AOV / GP Push", "category", _c(2), "MOF", "lookalike", "new_campaign", "CBO", hi_bud,
         "Carousel (1:1 Feed)", "1:1", ["Instagram Feed", "Facebook Feed"],
         "Complete Set / Higher-AOV Pairing", "category_collection",
         f"Lift order value and gross profit per order by showcasing complete {_c(2)} pairings."),
        ("Active Offer & Urgency Spotlight Static", "Seasonal / Gifting", "general", "Active Sale Offer", "BOF", "retargeting", "existing_campaign", "CBO", base_budget,
         "Offer / Urgency Static (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Clear Offer Framing + Urgency", "sale_event_lp",
         "Capture ready-to-buy retargeting demand with bold offer clarity routed straight to the Sale LP."),
        ("Hands-On Scale & Fit Demo Reel", "New Angle Test", "product", _c(3), "MOF", "lookalike", "new_campaign", "ABO", base_budget,
         "Video / Reel (9:16 Reels/Stories)", "9:16", ["Instagram Reels", "Instagram Stories"],
         "Real-Life Scale & Everyday Wearability", "product_pdp",
         f"Eliminate online size/scale doubt on {_c(3)} with a crisp 15s real-world demo sent to the PDP."),
        ("Untapped Category Discovery Lookalike Static", "Untapped Gap", "category", _c(5), "TOF", "lookalike", "new_campaign", "ABO", test_bud,
         "Static Image (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Fresh Category Entry Hook", "category_collection",
         f"Unlock under-advertised {_c(5)} demand among your top lookalike buyers."),
        ("3 Reasons Buyers Switch UGC Reel", "Social Proof & Trust", "general", "Core Brand Proof", "TOF", "broad", "default", "CBO", base_budget,
         "UGC / Founder Video (9:16 Reels/Stories)", "9:16", ["Instagram Reels", "Instagram Stories", "Facebook Reels"],
         "3-Point Customer Testimonial Listicle", "homepage_general",
         "Rapid-fire 3-reason UGC listicle tackling top buyer objections in under 20 seconds."),
        ("Hero SKU Price-to-Value Breakdown Static", "High-AOV / GP Push", "product", _c(1), "MOF", "retargeting", "new_campaign", "ABO", base_budget,
         "Comparison / Benefit Split Static (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed"],
         "Transparent Craft & Value Callout", "product_pdp",
         "Justify premium AOV with clean callout arrows explaining materials, finish, and guarantee."),
        ("Homepage vs Category Controlled Split Test", "Landing Page Test", "category", _c(0), "TOF", "broad", "new_campaign", "ABO", test_bud,
         "Static Image (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed"],
         "Clean Bestseller Grid + Direct Routing", "homepage_general",
         "Benchmark broad homepage discovery against collection routing using identical winning visual cues."),
        ("Unboxing First-Impression Reaction Reel", "Untapped Gap", "product", _c(6), "TOF", "broad", "new_campaign", "ABO", test_bud,
         "Close-up Product Craft / Unboxing Reel (9:16)", "9:16", ["Instagram Reels", "Instagram Stories"],
         "ASMR Packaging & Reveal Hook", "product_pdp",
         f"Test sensory unboxing storytelling on {_c(6)} to pull fresh cold buyers at low CPM."),
        ("Limited-Window Event Countdown Reel", "Seasonal / Gifting", "general", "Seasonal Event Picks", "TOF", "broad", "default", "CBO", hi_bud,
         "Offer / Urgency Reel (9:16 Reels/Stories)", "9:16", ["Instagram Reels", "Instagram Stories", "Facebook Reels"],
         "Fast-Cut Event Offer Montage", "sale_event_lp",
         "Pair 1.5s fast cuts of top bestsellers with crisp sale framing pointing to the Sale/Event LP."),
        ("Objection-Crusher FAQ Carousel", "Social Proof & Trust", "general", "Returns & Quality Assurance", "BOF", "retargeting", "existing_campaign", "CBO", test_bud,
         "Carousel (1:1 Feed)", "1:1", ["Instagram Feed", "Facebook Feed"],
         "Top 4 Buyer Questions Answered", "homepage_general",
         "Turn hesitant cart viewers into buyers by answering shipping, returns, and authenticity card-by-card."),
        ("Premium Gifting Tier High-GP Static", "High-AOV / GP Push", "category", _c(7), "TOF", "lookalike", "new_campaign", "CBO", hi_bud,
         "Static Image (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Elevated Gifting + Premium Packaging", "category_collection",
         f"Attract higher-ticket gift buyers on {_c(7)} optimized for maximum gross profit per order."),
        ("Collection Best-Sellers Bestseller Carousel", "Scale Winner", "category", _c(3), "TOF", "broad", "default", "CBO", hi_bud,
         "Multi-SKU Styling / Gifting Carousel (1:1 Feed)", "1:1", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Top-Rated Collection Lineup", "category_collection",
         f"Scale broad acquisition on {_c(3)} with a swipeable lineup of top-rated hero picks."),
        # Extra 6 blueprints (19..24) so replenishment after launch/dismiss stays 100% fresh & non-duplicate even offline
        ("Behind-the-Scenes Craft Process Reel", "New Angle Test", "general", "Brand Craftsmanship", "TOF", "broad", "new_campaign", "ABO", base_budget,
         "Close-up Product Craft / Unboxing Reel (9:16)", "9:16", ["Instagram Reels", "Instagram Stories"],
         "Maker Process & Quality Control", "homepage_general",
         "Show the real hands and quality checks behind every order to build immediate cold-audience trust."),
        ("Single-Product Review + Demo Split Static", "Landing Page Test", "product", _c(4), "BOF", "retargeting", "new_campaign", "ABO", test_bud,
         "Review / Social Proof Static (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed"],
         "Hero SKU Review + Direct PDP Link", "product_pdp",
         f"Send warm retargeting clicks directly to {_c(4)} PDP backed by a verified customer quote."),
        ("Everyday Routine Integration UGC Reel", "Untapped Gap", "category", _c(5), "TOF", "broad", "new_campaign", "ABO", test_bud,
         "UGC / Founder Video (9:16 Reels/Stories)", "9:16", ["Instagram Reels", "Instagram Stories"],
         "Day-in-the-Life Native Story", "category_collection",
         f"Blend natively into Reels with a relatable everyday routine featuring {_c(5)}."),
        ("Price-Tier Gift Finder Carousel", "Seasonal / Gifting", "category", _c(6), "MOF", "lookalike", "new_campaign", "CBO", base_budget,
         "Multi-SKU Styling / Gifting Carousel (1:1 Feed)", "1:1", ["Instagram Feed", "Facebook Feed"],
         "Curated Picks by Budget / Occasion", "sale_event_lp",
         "Help undecided shoppers pick fast by organizing carousel cards into clear gift-ready choices."),
        ("Myth vs Reality Education Static", "New Angle Test", "category", _c(2), "TOF", "lookalike", "new_campaign", "ABO", test_bud,
         "Comparison / Benefit Split Static (4:5 Feed)", "4:5", ["Instagram Feed", "Facebook Feed", "Instagram Explore"],
         "Buyer Education & Authority", "category_collection",
         "Position the brand as the trusted expert by busting one common category misconception."),
        ("VIP Repeat-Buyer Bundle Offer Reel", "High-AOV / GP Push", "general", "High-AOV Bundles", "BOF", "retargeting", "existing_campaign", "CBO", hi_bud,
         "Offer / Urgency Reel (9:16 Reels/Stories)", "9:16", ["Instagram Reels", "Instagram Stories"],
         "Bundle Savings + Free Express Perks", "sale_event_lp",
         "Drive higher basket size from warm audiences with a crisp bundle highlight to the Sale LP."),
    ]

    out: list[dict] = []
    for idx, (title, track, scope, cat, stage, aud, mpref, bl, bud, fmt_s, ar, pls, ang, lph, hook_line) in enumerate(specs):
        av = avatars[idx % len(avatars)]
        lmode, tcamp = _mode(mpref)
        fk = _infer_format_kind(fmt_s, ar)
        out.append({
            "title": title,
            "strategy_track": track,
            "one_line_hook": hook_line,
            "scope": scope,
            "category_or_product": cat,
            "stage": stage,
            "audience_preset": aud,
            "launch_mode": lmode,
            "target_campaign_name": tcamp,
            "budget_level": bl,
            "daily_budget": bud,
            "format": fmt_s,
            "format_kind": fk,
            "aspect_ratio": ar,
            "placements": pls,
            "lp_type_hint": lph,
            "avatar": {
                "name": av.get("name", "Core Buyer"),
                "age_range": av.get("age_range") or "25-54",
                "gender": av.get("gender") or "all",
                "regions": av.get("regions") or "Top converting regions",
                "psychographics": av.get("psychographics") or "Quality-conscious buyer valuing authenticity & effortless utility.",
                "core_desire": av.get("core_desire") or "Trusted craft with transparent value",
                "key_objection": av.get("key_objection") or "Online purchase confidence & exchange ease",
            },
            "angle": ang,
            "winning_elements": boosters,
            "avoid_elements": killers,
            "bare_bones_script": {
                "hook_0_3s": f"Open with {ang.lower()} — immediate clarity on {cat} in the first frame.",
                "body_3_12s": f"Showcase {cat} in natural light with clear detail, real-world context, and key differentiators.",
                "proof_offer_12_20s": "Layer verified customer proof, brand trust guarantee, and active website offer (if live).",
                "cta_end": f"Clean closing frame inviting shoppers to explore {cat} directly.",
                "visual_direction": _default_visual_direction(fk, title, cat, ang),
                "on_screen_text": [f"Discover {cat}"[:42], "Verified Quality & Proof", "Shop Direct Today"],
                "starter_headlines": [f"Shop {cat}"[:38], f"{ang[:28]} · Built to Last"[:38], "Trusted Quality · Easy Returns"],
            },
            "why_it_will_win": (
                f"[{track}] Pairs your account's top-ROAS visual elements with {stage} {aud} targeting, "
                f"Playbook #13 {lph.replace('_', ' ')} routing, and locked-off Meta enhancements.{note_suffix}"
            ),
        })
    return out


def _normalize_campaign(
    root: Path,
    raw: dict,
    *,
    rank: int,
    objective: str,
    base_budget: int,
    ref_pool: list[dict],
    now: str,
) -> dict:
    """Normalize and enrich a single campaign dict with Playbook #13 LP, reference creatives, and optimization goal."""
    cid = f"CS-{datetime.now().strftime('%m%d')}-{rank}-{secrets.token_hex(2)}"
    av = raw.get("avatar") if isinstance(raw.get("avatar"), dict) else {}
    sc = raw.get("bare_bones_script") if isinstance(raw.get("bare_bones_script"), dict) else {}
    fmt_str = _clean_str(raw.get("format"), 70) or "Static Image (4:5 Feed)"
    ar = _clean_str(raw.get("aspect_ratio"), 10) or ("9:16" if "video" in fmt_str.lower() or "reel" in fmt_str.lower() else "1:1" if "carousel" in fmt_str.lower() else "4:5")
    fmt_kind = _clean_str(raw.get("format_kind")).lower()
    if fmt_kind not in ("video", "static", "carousel"):
        fmt_kind = _infer_format_kind(fmt_str, ar)
    fmt_opt_key = "carousel" if fmt_kind == "carousel" else ("video" if fmt_kind == "video" else "single_image")

    aud_p = _clean_str(raw.get("audience_preset") or "broad").lower()
    if aud_p not in ("broad", "lookalike", "retargeting"):
        aud_p = "retargeting" if "retarget" in aud_p or "warm" in aud_p or "engaged" in aud_p else ("lookalike" if "look" in aud_p or "lal" in aud_p else "broad")
    stg_raw = _clean_str(raw.get("stage") or "TOF").upper()
    stg_p = stg_raw if stg_raw in ("TOF", "MOF", "BOF") else "TOF"

    title = _clean_str(raw.get("title"), 90) or f"Creative Test #{rank}"
    scope = _clean_str(raw.get("scope") or "category").lower()
    if scope not in ("category", "product", "general"):
        scope = "category"
    cat_or_prod = _clean_str(raw.get("category_or_product"), 80) or "Core Collection"
    angle = _clean_str(raw.get("angle"), 80) or "Craft & Trust"
    track = _norm_strategy_track(raw.get("strategy_track"))
    lp_hint = _norm_lp_hint(raw.get("lp_type_hint") or raw.get("landing_page_type"), scope)

    opt_rec = playbooks.recommend_optimization_goal(
        root, audience=aud_p, fmt=fmt_opt_key, stage=stg_p, optimize_for=objective
    )
    lp_rec = playbooks.recommend_landing_page(
        root,
        scope=scope,
        query=f"{cat_or_prod} {title} {angle}",
        audience=aud_p,
        stage=stg_p,
        objective=objective,
        lp_type_hint=lp_hint,
    )

    one_line_hook = _clean_str(raw.get("one_line_hook"), 180) or _clean_str(sc.get("hook_0_3s"), 180) or _clean_str(raw.get("why_it_will_win"), 180)
    vis_dir = _clean_str(sc.get("visual_direction"), 420) or _default_visual_direction(fmt_kind, title, cat_or_prod, angle)

    camp = {
        "id": cid,
        "rank": rank,
        "created_at": now,
        "objective": objective,
        "strategy_track": track,
        "one_line_hook": one_line_hook,
        "format_kind": fmt_kind,
        "lp_type_hint": lp_hint or lp_rec.get("lp_type") or "category_collection",
        "optimization_goal": opt_rec["goal"],
        "optimization_label": opt_rec["label"],
        "optimization_reason": opt_rec["reason"],
        "status": "planned",
        "title": title,
        "scope": scope,
        "category_or_product": cat_or_prod,
        "stage": stg_p,
        "audience_preset": aud_p,
        "launch_mode": "existing_campaign" if raw.get("launch_mode") == "existing_campaign" else "new_campaign",
        "target_campaign_name": _clean_str(raw.get("target_campaign_name"), 120) or None,
        "budget_level": "ABO" if _clean_str(raw.get("budget_level")).upper() == "ABO" else "CBO",
        "daily_budget": max(500, int(_num(raw.get("daily_budget"), base_budget))),
        "format": fmt_str,
        "aspect_ratio": ar,
        "placements": [_clean_str(p, 48) for p in (raw.get("placements") or ["Instagram Feed", "Facebook Feed"]) if _clean_str(p)][:5],
        "avatar": {
            "name": _clean_str(av.get("name"), 60) or "Core Buyer",
            "age_range": _clean_str(av.get("age_range"), 20) or "25-54",
            "gender": _clean_str(av.get("gender") or "all").lower(),
            "regions": _clean_str(av.get("regions"), 80) or "Top converting regions",
            "psychographics": _clean_str(av.get("psychographics"), 320),
            "core_desire": _clean_str(av.get("core_desire"), 180),
            "key_objection": _clean_str(av.get("key_objection"), 180),
        },
        "angle": angle,
        "winning_elements": [_clean_str(x, 120) for x in (raw.get("winning_elements") or []) if _clean_str(x)][:6],
        "avoid_elements": [_clean_str(x, 120) for x in (raw.get("avoid_elements") or []) if _clean_str(x)][:5],
        "bare_bones_script": {
            "hook_0_3s": _clean_str(sc.get("hook_0_3s"), 260),
            "body_3_12s": _clean_str(sc.get("body_3_12s"), 300),
            "proof_offer_12_20s": _clean_str(sc.get("proof_offer_12_20s"), 260),
            "cta_end": _clean_str(sc.get("cta_end"), 200),
            "visual_direction": vis_dir,
            "on_screen_text": [_clean_str(x, 80) for x in (sc.get("on_screen_text") or []) if _clean_str(x)][:4],
            "starter_headlines": [_clean_str(x, 50) for x in (sc.get("starter_headlines") or []) if _clean_str(x)][:4],
        },
        "why_it_will_win": _clean_str(raw.get("why_it_will_win"), 380),
        "suggested_landing_page": lp_rec,
        "reference_creatives": [],
        "brief_md": "",
        "brief_model": None,
        "brief_provider": None,
        "brief_connection": None,
        "brief_seconds": None,
        "brief_ai": False,
        "brief_generated_at": None,
        "gdoc_url": None,
        "gdoc_id": None,
        "uploaded_files": [],
    }
    camp["reference_creatives"] = _match_reference_creatives(ref_pool, camp, k=2)
    return camp


def current_prices(root: Path) -> str:
    """Today's selling prices for prompts: the setup interview's price list, else the price table in the brand's
    products file. Empty when neither exists (the prompt then says nothing about price)."""
    try:
        import yaml
        ans = Path(root) / "setup" / "answers.yaml"
        rows = ((yaml.safe_load(ans.read_text(encoding="utf-8")) or {}).get("answers") or {}).get("price_list") if ans.exists() else None
        rows = rows.get("value") if isinstance(rows, dict) else rows
        if rows:
            return "\n".join(f"- {r.get('product')}: {r.get('price')}" + (f" (since {r['since']})" if r.get("since") else "")
                             for r in rows if isinstance(r, dict) and r.get("product"))[:1200]
    except Exception:
        pass
    p = Path(root) / "brand_brain" / "02_products.md"
    if p.exists():
        lines = [ln.strip() for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines()
                 if ln.strip().startswith("|") and re.search(r"[₹$£€]\s?\d|Rs\.?\s?\d|(INR|USD|EUR|GBP|AED|AUD|CAD|SGD)\s?\d", ln)]
        return "\n".join(lines[:12])[:1200]
    return ""


def never_allowed_rules(root: Path) -> str:
    """Hard brand rules (e.g. 'Never allowed: countdowns, fake scarcity, discounts') from 05_offers_and_calendar.md."""
    p = Path(root) / "brand_brain" / "05_offers_and_calendar.md"
    if not p.exists():
        return ""
    lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    hits = []
    for ln in lines:
        s = ln.strip()
        if re.search(r"never\s+allowed|do\s+not\s+use|forbidden|off[- ]limits|urgency\s+that\s+is\s+allowed", s, re.I):
            hits.append(s.lstrip("-* ").strip())
    return "\n".join(f"- {h}" for h in hits[:8])[:1000]


def _build_campaigns_prompt(
    count: int,
    opt_text: str,
    focus_note: str,
    base_budget: int,
    evn: dict,
    lp_summary: dict,
    analysis: dict,
    books: dict,
    *,
    avoid_titles: list[str] | None = None,
    prices: str = "",
    never_allowed: str = "",
) -> str:
    avoid_clause = (
        "\n" + "NEVER invent proof: no customer counts, review counts, ratings, awards, certifications or quotes from named "
        "people unless they appear in the data above. Write a placeholder like [real review] instead." + "\n"
    )
    if prices:
        avoid_clause += (
            "\nCURRENT SELLING PRICES (the only prices to quote in copy; an AOV is an average over old prices, never a price):\n"
            f"{prices}\n"
        )
    if never_allowed:
        avoid_clause += (
            "\nBRAND GUARDRAILS — STRICTLY OBEY (violating any rule below invalidates the idea):\n"
            f"{never_allowed}\n"
        )
    if avoid_titles:
        avoid_clause += (
            f"\nIMPORTANT: Do NOT repeat or closely paraphrase any of these existing/archived campaign titles:\n"
            f"{json.dumps(avoid_titles[:40], ensure_ascii=False)}\n"
        )
    forbids_urgency = bool(re.search(r"urgency|countdown|scarcity|discount", never_allowed or "", re.I))
    fmt_tail = (
        "Close-up Product Craft / Unboxing Reel (9:16), and Problem-Solution / Milestone Story Static & Reel.\n"
        if forbids_urgency
        else "Close-up Product Craft / Unboxing Reel (9:16), and Offer / Urgency Static & Reel.\n"
    )
    prompt = (
        f"You are an autonomous D2C Creative Director & Senior Meta Media Buyer. Today is {date.today().isoformat()}.\n"
        f"OBJECTIVE: {opt_text}.\n"
        f"Reverse-engineer EXACTLY {count} genuinely diverse, distinct, high-probability Creative & Campaign Strategy Recommendations "
        "this brand should produce and test next.\n"
        "SPREAD THE IDEAS BROADLY ACROSS ALL 4 DIMENSIONS:\n"
        "1. FORMATS: mix Static Image (4:5), Video / Reel (9:16), Carousel (1:1), UGC / Founder Video (9:16), "
        "Review / Social Proof Static (4:5), Comparison / Benefit Split Static (4:5), Multi-SKU Styling / Gifting Carousel (1:1), "
        f"{fmt_tail}"
        f"2. STRATEGY TRACKS: cover all 7 tracks: {', '.join(STRATEGY_TRACKS)}.\n"
        "3. FUNNEL STAGES & AUDIENCES: balance TOF Broad, TOF Lookalike, MOF Engaged, and BOF Retargeting.\n"
        "4. LANDING PAGE TYPES (explicitly use Playbook #13 landing_pages data!): spread across 'homepage_general', "
        "'category_collection', 'product_pdp', and 'sale_event_lp' — scale proven Homepage/Category winners AND include controlled "
        "tests for under-tested Product PDPs and high-ROAS Sale/Event LPs.\n"
        f"{avoid_clause}"
        f"Return ONLY valid JSON: {{\"campaigns\": [ ... EXACTLY {count} objects ... ]}}.\n"
        "Each campaign object MUST be CONCISE (keep every text value short — 1 crisp phrase/sentence max; the deep brief is generated on-demand later) and have these exact keys:\n"
        "- title: crisp 3-7 word campaign concept title (unique!)\n"
        "- strategy_track: 'Scale Winner' | 'New Angle Test' | 'Landing Page Test' | 'High-AOV / GP Push' | 'Social Proof & Trust' | 'Untapped Gap' | 'Seasonal / Gifting'\n"
        "- one_line_hook: 1 short plain-English sentence (<=120 chars)\n"
        "- scope: 'category' | 'product' | 'general'\n"
        "- category_or_product: specific product category, hero SKU type, or 'General Brand'\n"
        "- lp_type_hint: 'homepage_general' | 'category_collection' | 'product_pdp' | 'sale_event_lp'\n"
        "- stage: 'TOF' | 'MOF' | 'BOF'\n"
        "- audience_preset: 'broad' | 'lookalike' | 'retargeting'\n"
        "- launch_mode: 'new_campaign' | 'existing_campaign' (follow the Existing vs New Campaign Playbook)\n"
        "- target_campaign_name: running campaign name if existing_campaign, else null\n"
        "- budget_level: 'CBO' | 'ABO'\n"
        "- daily_budget: integer in INR (e.g. 5000)\n"
        "- format: specific format label (e.g. 'Static Image (4:5 Feed)', 'UGC / Founder Video (9:16 Reels)', 'Carousel (1:1 Feed)')\n"
        "- format_kind: 'video' | 'static' | 'carousel'\n"
        "- aspect_ratio: '9:16' | '4:5' | '1:1'\n"
        "- placements: array of 2-3 winning placements\n"
        "- avatar: {name, age_range, gender ('women'|'all'|'men'), psychographics (1 short line <=100 chars), key_objection (<=80 chars)}\n"
        "- angle: short creative angle label (<=45 chars)\n"
        "- winning_elements: array of 3 short proven ROAS-lifting tags\n"
        "- avoid_elements: array of 2 short ROAS-killing tags\n"
        "- bare_bones_script: {hook_0_3s (<=100 chars), body_3_12s (<=110 chars), proof_offer_12_20s (<=100 chars), cta_end (<=80 chars), visual_direction (<=140 chars), starter_headlines (array of 2 headlines <=40 chars)}\n"
        "- why_it_will_win: 1 crisp plain-English sentence citing exact account metrics (<=160 chars)."
    )
    ctx_blob = json.dumps({
        "objective": opt_text,
        "buyer_focus_note": focus_note or None,
        "default_daily_budget": base_budget,
        "existing_vs_new": {
            "default_mode": evn.get("default_mode"),
            "existing_starvation_pct": evn.get("existing_starvation_pct"),
            "running_campaigns": [r.get("name") for r in (evn.get("running_campaigns") or [])[:4]],
        },
        "landing_page_playbook_13": {
            "summary_line": lp_summary.get("summary_line"),
            "by_type": [
                {"type": r.get("lp_type"), "roas": r.get("roas"), "aov": r.get("aov"), "spend": r.get("spend"), "ads": r.get("n_ads")}
                for r in (lp_summary.get("by_type") or [])[:5]
            ],
            "top_urls": [{"path": r.get("path"), "roas": r.get("roas")} for r in (lp_summary.get("top_urls") or [])[:6]],
            "untested_types": (lp_summary.get("untested_types") or [])[:3],
        },
        "gemini_2yr_summary": ((analysis.get("synthesis") or {}).get("executive_summary") or "")[:360],
        "creative_intel_library_ads": [
            {k: a.get(k) for k in ("ad", "spend", "cpa", "roas", "hook_rate_3s", "hook_type", "angle", "talent", "script_archetype",
                                   "first_line", "time_to_product_s", "length_s")}
            for a in ((analysis.get("creative_intel") or {}).get("library_ads") or [])[:10]
        ],
        "customer_avatars": [
            {"name": a.get("name"), "demo": a.get("demographics"), "cats": a.get("best_categories")}
            for a in ((analysis.get("synthesis") or {}).get("customer_avatars") or [])[:3]
        ],
        "top_boosters": [
            f"{b.get('dimension')}: {b.get('value')} ({b.get('roas')}x)"
            for b in ((analysis.get("stats") or {}).get("boosters") or [])[:8]
        ],
        "top_killers": [
            f"{k.get('dimension')}: {k.get('value')} ({k.get('roas')}x)"
            for k in ((analysis.get("stats") or {}).get("killers") or [])[:6]
        ],
        "playbooks": {
            k: books.get(k, "")[:420]
            for k in ("ad_copy", "creative_archetypes", "campaign_structure", "optimization_goal", "demographics", "placements", "landing_pages", "live_context")
            if books.get(k)
        },
    }, ensure_ascii=False)
    return prompt + "\n\nCONTEXT:\n" + ctx_blob


def generate_test_campaigns(root: Path, body: dict | None = None) -> dict:
    """Reverse-engineer 18 (configurable 5..20) diverse Creative Test Campaigns from all 13 Playbooks + 2-Year Analysis."""
    root = Path(root)
    body = body or {}
    focus_note = _clean_str(body.get("note"))
    objective = _clean_str(body.get("objective") or "roas").lower()
    if objective not in ("roas", "poas", "gp_per_order"):
        objective = "roas"
    try:
        count = max(5, min(20, int(body.get("count") or 18)))
    except (TypeError, ValueError):
        count = 18

    analysis = _read_json(_analysis_path(root), None)
    if not analysis or body.get("reanalyze"):
        analysis = analyze_historical_creatives(root)

    pb_bundle = playbooks.get_bundle(root)
    books = {b["id"]: b["content"][:1500] for b in (pb_bundle.get("playbooks") or [])}
    evn = playbooks.existing_vs_new_summary(root)
    lp_summary = playbooks.landing_page_summary(root)
    ref_pool = _fetch_reference_creatives(root, limit=40)
    d = launch.defaults(root)
    base_budget = int((d.get("campaign") or {}).get("daily_budget") or 5000)

    opt_text = {
        "roas": "Maximize ROAS",
        "poas": "Maximize Profit Margin (POAS)",
        "gp_per_order": "Maximize Gross Profit per Order (higher-AOV / higher-margin categories & bundles)",
    }[objective]

    prices_now = current_prices(root)
    guardrails = never_allowed_rules(root)
    full_prompt = _build_campaigns_prompt(
        count, opt_text, focus_note, base_budget, evn, lp_summary, analysis, books,
        prices=prices_now, never_allowed=guardrails,
    )
    ai_camps: list[dict] = []
    ai_used = False
    gen_model = ""

    # Speed optimization: split >=12 ideas into 3 parallel batches of 6 (e.g. 6+6+6=18) on Gemini Hydrogen/Neon (~14-20s total, zero MAX_TOKENS!)
    if count >= 12:
        from concurrent.futures import ThreadPoolExecutor
        n1 = count // 3
        n2 = (count - n1) // 2
        n3 = count - n1 - n2
        batches = [
            (n1, "BATCH 1 (Scale & High-AOV): focus on Scale Winner & High-AOV / GP Push across Video 9:16, Static 4:5 & Carousel 1:1 routing to proven Homepage & top Category pages."),
            (n2, "BATCH 2 (Angles & Landing Pages): focus on New Angle Test & Landing Page Test — include controlled Product PDP tests and Homepage vs Category splits across TOF Broad & Lookalike."),
            (n3, "BATCH 3 (Trust, Gaps & Seasonal): focus on Social Proof & Trust, Untapped Gap & Seasonal / Gifting — include UGC/Founder Reels, Review Statics, Multi-SKU Carousels & Sale/Event LP MOF/BOF tests."),
        ]
        prompts = [
            _build_campaigns_prompt(bn, opt_text, (focus_note + " | " if focus_note else "") + bdir, base_budget, evn, lp_summary, analysis, books,
                                   prices=prices_now)
            for bn, bdir in batches
        ]
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = [pool.submit(_call_analysis_json, root, bp, timeout=45, max_tokens=10000) for bp in prompts]
            results = [f.result() for f in futs]
        seen_t: set[str] = set()
        for r_item, m_item in results:
            if isinstance(r_item, dict) and isinstance(r_item.get("campaigns"), list):
                if m_item and not gen_model:
                    gen_model = m_item
                for c in r_item["campaigns"]:
                    if not isinstance(c, dict):
                        continue
                    tl = _clean_str(c.get("title")).lower()
                    if tl and tl not in seen_t:
                        seen_t.add(tl)
                        ai_camps.append(c)
        if len(ai_camps) >= 3:
            ai_camps = ai_camps[:count]
            ai_used = True
    else:
        res, gen_model = _call_analysis_json(root, full_prompt, timeout=50, max_tokens=10000)
        if isinstance(res, dict) and isinstance(res.get("campaigns"), list) and len(res["campaigns"]) >= 3:
            ai_camps = [c for c in res["campaigns"] if isinstance(c, dict)][:count]
            ai_used = True

    # Deterministic 24-blueprint pool (full fallback when offline, or clean top-up if AI returned fewer than count)
    if len(ai_camps) < count:
        seen_titles = {_clean_str(c.get("title")).lower() for c in ai_camps}
        blueprints = _deterministic_blueprints(
            root, analysis, evn, lp_summary, base_budget, objective=objective, focus_note=focus_note
        )
        for bp in blueprints:
            if len(ai_camps) >= count:
                break
            tl = _clean_str(bp.get("title")).lower()
            if tl and tl not in seen_titles:
                seen_titles.add(tl)
                ai_camps.append(bp)

    now = datetime.now().isoformat(timespec="seconds")
    normalized = [
        _normalize_campaign(
            root, c, rank=idx, objective=objective, base_budget=base_budget, ref_pool=ref_pool, now=now
        )
        for idx, c in enumerate(ai_camps[:count], 1)
    ]

    prev_store = _read_json(_campaigns_path(root), {})
    prev_archived = list(prev_store.get("archived_campaigns") or []) if isinstance(prev_store, dict) else []

    payload = {
        "generated_at": now,
        "objective": objective,
        "focus_note": focus_note,
        "ai": ai_used,
        "generation_model": (gen_model or None) if ai_used else None,
        "count": len(normalized),
        "campaigns": normalized,
        "archived_campaigns": prev_archived,
    }
    _write_json(_campaigns_path(root), payload)
    return payload


# ------------------------------------------------------------------ 3. On-Demand Deep Structured Brief Generator

def _render_brief_md(
    camp: dict,
    site: dict,
    rag_winners: list[dict],
    *,
    analysis: dict | None = None,
    lp_summary: dict | None = None,
) -> str:
    """Clean, plain-English 6-section fallback brief covering Media Buyer, Designer, Flexible Concept & Copywriter."""
    av = camp.get("avatar") or {}
    sc = camp.get("bare_bones_script") or {}
    lp = camp.get("suggested_landing_page") if isinstance(camp.get("suggested_landing_page"), dict) else {}
    ar = camp.get("aspect_ratio") or "4:5"
    fk = _clean_str(camp.get("format_kind")) or _infer_format_kind(camp.get("format") or "", ar)
    safe_zone = (
        "1080×1920 (9:16). Keep top 14% and bottom 20% clear of text/logos for Reels & Stories UI overlays."
        if ar == "9:16" else
        "1080×1350 (4:5) or 1080×1080 (1:1). Keep focal product and headline inside the center 85% safe zone."
    )
    offers = [_html.unescape(str(o)) for o in (site.get("offers") or ["Use evergreen brand positioning (no unapproved discounts)."])]
    trust = [_html.unescape(str(t)) for t in (site.get("trust_signals") or ["Include confirmed brand guarantees & easy exchange/return policy."])]

    # Winning historical reference creatives
    ref_lines: list[str] = []
    for rc in (camp.get("reference_creatives") or [])[:3]:
        roas_v = _num(rc.get("roas"))
        sp_v = int(_num(rc.get("spend")))
        link_bits = []
        if _clean_url(rc.get("destination_url")):
            link_bits.append(f"[Landing Page]({rc['destination_url']})")
        if _clean_url(rc.get("thumbnail_url")):
            link_bits.append(f"[Preview Image]({rc['thumbnail_url']})")
        links_s = f" · {' · '.join(link_bits)}" if link_bits else ""
        ref_lines.append(
            f"- **{rc.get('ad_name') or 'Winning Ad'}** — **{roas_v:.2f}× ROAS** on ₹{sp_v:,} ({rc.get('format') or 'ad'}) · {rc.get('why_relevant') or ''}{links_s}"
        )
    if not ref_lines:
        for w in (rag_winners or [])[:3]:
            if w.get("source") != "warehouse":
                continue
            r_val = _num(w.get("roas"))
            if r_val <= 0:
                continue
            hl = _html.unescape(str(w.get("headline") or "Top winner"))
            pt = _html.unescape(str(w.get("primary_text") or "")[:120].replace("\n", " "))
            ref_lines.append(f"- **{r_val:.2f}× ROAS** (`{w.get('format')}`): *{hl}* — {pt}")

    # Account data proof line
    st = (analysis or {}).get("stats") or {}
    syn = (analysis or {}).get("synthesis") or {}
    proof_bullets = [
        f"- **Core Thesis**: {camp.get('one_line_hook') or camp.get('why_it_will_win') or 'Test a high-probability creative concept grounded in account data.'}",
        f"- **Why It Wins**: {camp.get('why_it_will_win') or 'Combines proven winning visual cues with optimal placement & landing page routing.'}",
    ]
    if _num(st.get("baseline_roas")) > 0:
        proof_bullets.append(
            f"- **Account Benchmark**: {st['baseline_roas']}× baseline ROAS across {int(_num(st.get('total_ads_analyzed')))} ads (₹{int(_num(st.get('total_spend'))):,} spend)."
        )
    if syn.get("executive_summary"):
        proof_bullets.append(f"- **Creative Intelligence Takeaway**: {syn['executive_summary']}")
    if lp.get("why"):
        proof_bullets.append(f"- **Landing Page Proof (Playbook #13)**: {lp['why']}")

    lp_url = lp.get("url") or site.get("url") or "(Brand Homepage)"
    lp_label = lp.get("lp_type_label") or "Recommended Page"
    lp_roas_s = f"{_num(lp.get('lp_roas')):.2f}× ROAS" if _num(lp.get("lp_roas")) > 0 else "Controlled test"
    lp_aov_s = f"₹{int(_num(lp.get('lp_aov'))):,} AOV" if _num(lp.get("lp_aov")) > 0 else ""
    lp_stats_s = f" ({lp_roas_s}{', ' + lp_aov_s if lp_aov_s else ''})" if lp_roas_s else ""

    # Section 4 tailored flexibly to format_kind (video vs static vs carousel)
    if fk == "video":
        concept_lines = [
            "*Treat this as a flexible creative guide, not a rigid word-for-word script. Adapt pacing and phrasing so it feels natural on camera.*",
            "",
            "### Hook Options (First 0–3 Seconds — Pick 1 or Shoot 2 Variations)",
            f"- **Option A (Visual Proof)**: {sc.get('hook_0_3s') or 'Open straight on the product in natural light with an unmistakable focal shot.'}",
            f"- **Option B (Problem / Desire Question)**: Lead with a direct 5-word question speaking to {av.get('name', 'the core buyer')}'s top desire ({av.get('core_desire') or 'everyday confidence & quality'}).",
            f"- **Option C (Social Proof / Curiosity)**: Start with a real buyer quote or 'Why buyers keep switching to {camp.get('category_or_product')}' text overlay.",
            "",
            "### Middle Story & Product Proof Beats (3–15 Seconds)",
            f"- **Product & Story**: {sc.get('body_3_12s') or 'Show the product in real-world use, close-up detail, and crisp natural lighting.'}",
            f"- **Trust & Objection Handling**: {sc.get('proof_offer_12_20s') or 'Address the #1 buyer hesitation with verified ratings, guarantees, or active website offer.'}",
            "",
            "### Closing CTA Beat & On-Screen Text Ideas",
            f"- **Closing Beat**: {sc.get('cta_end') or 'Clean end card with product collection name and clear Shop Now prompt.'}",
            *[f"- **On-Screen Text Idea**: `{t}`" for t in (sc.get("on_screen_text") or ["Verified Quality", "Easy Returns", "Shop Direct"])],
        ]
    elif fk == "carousel":
        cat_name = camp.get("category_or_product") or "Core Picks"
        concept_lines = [
            "*Flexible 5-card swipe flow — keep visual framing consistent across cards so swiping feels effortless.*",
            "",
            "| Card | Visual Focus | Headline (<=40 chars) | Sub-Headline (<=30 chars) |",
            "|---|---|---|---|",
            f"| **Card 1 (Hook)** | Best-selling hero shot of {cat_name} in crisp natural light | {f'Meet Our Best-Selling {cat_name}'[:40]} | {'Swipe to explore top picks'[:30]} |",
            f"| **Card 2 (Detail)** | Close-up craft / texture / key benefit callout | {'Built for Everyday Wear'[:40]} | {'Verified quality & finish'[:30]} |",
            f"| **Card 3 (Variety)** | Second hero style or pairing option | {'Find Your Perfect Match'[:40]} | {'Curated for every occasion'[:30]} |",
            f"| **Card 4 (Proof)** | Real buyer review quote + star rating overlay | {'Loved by Real Customers'[:40]} | {'Easy returns & support'[:30]} |",
            f"| **Card 5 (CTA)** | Clean collection/offer lockup directing to landing page | {f'Shop {cat_name} Direct'[:40]} | {'Fast, insured delivery'[:30]} |",
            "",
            f"- **Visual Flow Notes**: {sc.get('visual_direction') or 'Keep consistent lighting, typography, and safe-zone margins across every square 1:1 card.'}",
        ]
    else:
        concept_lines = [
            "*Flexible static layout blueprint — keep the eye path simple (1 hero visual → 1 bold headline → 1 proof cue).*",
            "",
            f"- **Visual Hierarchy**: {sc.get('visual_direction') or 'Hero product fills 60%+ of the 4:5 frame with breathing room around the headline.'}",
            f"- **Focal Subject**: {sc.get('body_3_12s') or 'Sharp, natural-light close-up of the hero product showing texture, scale, and craftsmanship.'}",
            f"- **Headline & Text Overlay Cues**: {sc.get('hook_0_3s') or 'Keep top headline to 4–6 scannable words readable in 1 second on mobile.'}",
            *[f"- **Overlay / Badge Idea**: `{t}`" for t in (sc.get("on_screen_text") or ["Verified Craft", "Loved by Buyers", "Shop Direct"])],
            f"- **Trust & Offer Anchor**: {sc.get('proof_offer_12_20s') or 'Place one subtle trust badge or active promo strip near the lower safe zone.'}",
        ]

    cat_lbl = camp.get("category_or_product") or "our core collection"
    starters_hl = list(sc.get("starter_headlines") or [])
    while len(starters_hl) < 4:
        fallbacks = [
            f"Shop {cat_lbl}"[:38],
            f"{camp.get('angle') or 'Crafted to Last'}"[:38],
            "Verified Quality · Easy Returns",
            "Discover Top Customer Favorites",
        ]
        nxt = fallbacks[len(starters_hl) % len(fallbacks)]
        if nxt not in starters_hl:
            starters_hl.append(nxt)
        else:
            starters_hl.append(f"Explore {cat_lbl} Now"[:38])

    primary_draft_1 = (
        f"{camp.get('one_line_hook') or f'Discover {cat_lbl} made for everyday confidence.'}\n"
        f"- {trust[0]}\n"
        f"- {offers[0]}\n"
        f"Tap Shop Now to explore directly."
    )
    primary_draft_2 = (
        f"Looking for {cat_lbl.lower()} you'll actually reach for on repeat? "
        f"{av.get('core_desire') or 'We combine honest craftsmanship with transparent value'} — without the usual guesswork. "
        f"{trust[0]}."
    )

    launch_plan_s = (
        f"Add to existing campaign: **{camp.get('target_campaign_name')}**"
        if camp.get("launch_mode") == "existing_campaign" and camp.get("target_campaign_name") else
        "Launch as a dedicated **New Campaign**"
    )

    return "\n".join([
        f"# Creative & Campaign Brief — {camp['title']}",
        "",
        f"> **Brief ID**: `{camp['id']}` · **Track**: {camp.get('strategy_track') or 'Strategy Test'} · **Category / Scope**: {camp['category_or_product']} ({camp['scope'].title()}) · **Generated**: {date.today().isoformat()}",
        "",
        "## 1. The Idea & Why We're Launching This (Hypothesis)",
        *proof_bullets,
        "",
        "## 2. Media Buyer Setup Sheet",
        "| Setting | Recommendation |",
        "|---|---|",
        f"| **Campaign Structure** | **{camp.get('budget_level', 'CBO')}** · ₹{int(camp.get('daily_budget') or 5000):,}/day |",
        f"| **Existing vs New Campaign** | {launch_plan_s} |",
        f"| **Funnel & Audience** | **{camp['stage']}** · {camp.get('audience_preset', 'broad').title()} |",
        f"| **Target Age & Gender** | {str(av.get('gender', 'all')).title()}, ages **{av.get('age_range', '25-54')}** ({av.get('regions', 'Top converting regions')}) |",
        f"| **Placements** | {', '.join(camp.get('placements') or ['Instagram Feed', 'Facebook Feed'])} |",
        f"| **Optimization Goal** | **{camp.get('optimization_label') or 'Maximise value of conversions'}** (`{camp.get('optimization_goal') or 'VALUE'}`) — {camp.get('optimization_reason') or ''} |",
        "| **Advantage+ Enhancements** | **ALL 22 Toggles Locked OFF (`OPT_OUT`)** — zero auto-crop, auto-music, or text translation |",
        f"| **Suggested Landing Page** | [{lp.get('title') or lp_label}]({lp_url}) (`{lp_label}`{lp_stats_s}) — {lp.get('why') or 'Matched via Playbook #13 routing.'} |",
        "",
        "## 3. Designer & Creative Direction",
        f"- **Format & Safe Zones**: **{camp['format']}** — {safe_zone}",
        f"- **Target Customer**: **{av.get('name', 'Core Buyer')}** — {av.get('psychographics', '')}",
        f"- **Core Desire / Objection**: Wants *{av.get('core_desire') or 'trusted quality'}*; overcome *{av.get('key_objection') or 'online buying hesitation'}*.",
        f"- **Aesthetic, Lighting & Framing**: {sc.get('visual_direction') or 'Crisp natural lighting, uncluttered framing, and immediate product clarity.'}",
        "",
        "### Must-Include Proven Elements (ROAS Boosters)",
        *[f"- {e}" for e in (camp.get("winning_elements") or ["Clear product focal point in frame 1", "Verified social proof"])],
        "",
        "### Do NOT Include (ROAS Killers)",
        *[f"- {e}" for e in (camp.get("avoid_elements") or ["Cluttered text overlays", "Generic stock visuals"])],
        "- Never rely on Meta auto-enhancements, auto-captions, or stock audio overlays (locked OFF at launch).",
        "",
        "### Reference Winning Creatives (From Your Account)",
        *(ref_lines or ["- Check Playbooks → Creative Visuals & Ad Copy for top historical brand references."]),
        "",
        "## 4. Flexible Concept Outline (Creative Guide — Not Rigid)",
        *concept_lines,
        "",
        "## 5. Copywriter Angles & Ready-to-Use Starters",
        f"- **Primary Angle to Pursue**: **{camp.get('angle', 'Craft & Trust')}**",
        f"- **Active Website Offers**: {'; '.join(offers[:2])}",
        f"- **Verified Trust Signals**: {'; '.join(trust[:3])}",
        "",
        "### 3 Scroll-Stopping Opening Hooks",
        f"1. {sc.get('hook_0_3s') or f'Why buyers are choosing {cat_lbl} right now.'}",
        f"2. Still hesitating on buying {cat_lbl.lower()} online? Here is what changes minds.",
        f"3. Meet the {cat_lbl.lower()} piece our customers come back for again and again.",
        "",
        "### 2 Primary Text Starters",
        f"**Draft A (Direct & Scannable)**\n\n{primary_draft_1}",
        "",
        f"**Draft B (Story & Objection-Handling)**\n\n{primary_draft_2}",
        "",
        "### 4 Headlines (<=40 Characters)",
        *[f"- {hl[:40]}" for hl in starters_hl[:4]],
        "",
        "- **CTA Button**: `SHOP_NOW`",
        "",
        "## 6. Success Criteria & Next Step",
        f"- **Primary Metric**: **{camp.get('objective', 'roas').replace('_', ' ').upper()}** (benchmark against account baseline {_num(st.get('baseline_roas')) or 2.5:.2f}× ROAS & LP benchmark {lp_roas_s}).",
        "- **Early Read & Kill / Scale Rule**: Give the test 3–5 days (at least 2× target CPA spend). Pause if CTR < 0.8% and zero ATC/purchases after 2× CPA; scale +20% every 48h or graduate into a scaling CBO once ROAS beats account target across 5+ purchases.",
        "- **Next Step**: Once the finished creative asset is exported, drop it directly onto this campaign card in **Plan next → Creative Studio** to auto-load all targeting, copy, and landing page UTMs for 1-click Meta launch.",
    ])


def _build_ai_brief_prompts(
    camp: dict,
    analysis: dict | None,
    lp_summary: dict,
    books: dict,
    site: dict,
    rag: list[dict],
) -> tuple[str, str]:
    fk = _clean_str(camp.get("format_kind")) or _infer_format_kind(camp.get("format") or "", camp.get("aspect_ratio") or "")
    if fk == "video":
        sec4_guide = (
            "Since this is a VIDEO/REEL creative: provide 2–3 flexible 0–3s hook options (different ways to open), "
            "middle story & product proof beats, closing CTA beat, and on-screen text ideas. Keep it flexible so talent/editors have creative room."
        )
    elif fk == "carousel":
        sec4_guide = (
            "Since this is a CAROUSEL creative: provide a clean 4–5 card narrative arc (table or bullets) with "
            "visual focus, 1 headline (<=40 chars), and 1 sub-headline (<=30 chars) per card."
        )
    else:
        sec4_guide = (
            "Since this is a STATIC IMAGE creative: provide visual hierarchy, focal subject, layout balance, "
            "text overlay cues (4–6 word scannable copy), and trust/offer badge placement."
        )

    system_prompt = (
        "You are a senior D2C Creative Director and Performance Media Buyer writing a practical, execution-ready "
        "Creative & Campaign Brief for a founder, media buyer, designer, and copywriter.\n"
        "STYLE RULES:\n"
        "- Write in clear, simple, plain English. Zero corporate fluff, zero buzzwords.\n"
        "- Ground every claim in the real brand data, Playbook #13 landing page numbers, and historical winning ads provided.\n"
        "- Never invent discounts or offers that are not in the brand's live website context.\n"
        "- Keep the creative concept flexible (an inspiring guide, not a rigid micromanaged script).\n"
        "- Output ONLY clean GitHub-Flavored Markdown with these EXACT 6 headings:\n"
        f"# Creative & Campaign Brief — {camp['title']}\n"
        "## 1. The Idea & Why We're Launching This (Hypothesis)\n"
        "## 2. Media Buyer Setup Sheet\n"
        "## 3. Designer & Creative Direction\n"
        "## 4. Flexible Concept Outline (Creative Guide — Not Rigid)\n"
        "## 5. Copywriter Angles & Ready-to-Use Starters\n"
        "## 6. Success Criteria & Next Step\n"
    )

    user_ctx = {
        "campaign_card": camp,
        "format_outline_instruction": sec4_guide,
        "section_checklist": {
            "section_1": "Plain-English thesis + exact data proof from Gemini creative analysis, account ROAS, audience/age/gender, format, and Playbook #13 landing page history.",
            "section_2": "Clean Markdown table covering Campaign Structure (ABO/CBO), Existing vs New Campaign, Daily Budget, Audience & Funnel Stage, Age & Gender, Placements, Optimization Goal (VALUE vs Conversions), Advantage+ Enhancements Locked OFF (all 22 OFF), and Suggested Landing Page URL + Why This Page Type Wins.",
            "section_3": "Format & Safe Zones, Aesthetic / Mood / Lighting / Colour / Framing, Must-Include Proven Elements, Do NOT Include ROAS Killers, and Reference Winning Creatives with exact ROAS, spend & clickable links.",
            "section_4": sec4_guide,
            "section_5": "Core angles to pursue, 3 scroll-stopping hooks, 2 primary text drafts matching brand voice & active website promos, 4 headlines (<=40 chars each), and CTA button.",
            "section_6": "Primary metric that proves a winner, concrete kill/scale rule, and reminder to drop finished asset into Creative Studio to launch.",
        },
        "creative_analysis_2yr": {
            "executive_summary": ((analysis or {}).get("synthesis") or {}).get("executive_summary"),
            "baseline_roas": ((analysis or {}).get("stats") or {}).get("baseline_roas"),
            "total_ads_analyzed": ((analysis or {}).get("stats") or {}).get("total_ads_analyzed"),
            "total_spend": ((analysis or {}).get("stats") or {}).get("total_spend"),
            "boosters": ((analysis or {}).get("stats") or {}).get("boosters", [])[:8],
            "killers": ((analysis or {}).get("stats") or {}).get("killers", [])[:6],
            "avatars": ((analysis or {}).get("synthesis") or {}).get("customer_avatars", [])[:3],
        },
        "landing_page_playbook_13": {
            "summary_line": lp_summary.get("summary_line"),
            "by_type": (lp_summary.get("by_type") or [])[:5],
            "by_stage": (lp_summary.get("by_stage") or [])[:6],
            "untested_types": (lp_summary.get("untested_types") or [])[:4],
        },
        "live_website": {
            "url": site.get("url"),
            "offers": (site.get("offers") or [])[:5],
            "trust_signals": (site.get("trust_signals") or [])[:6],
        },
        "rag_winning_copies": [
            {
                "source": w.get("source"),
                "format": w.get("format"),
                "roas": w.get("roas"),
                "spend": w.get("spend"),
                "headline": w.get("headline"),
                "primary_text": str(w.get("primary_text") or "")[:260],
            }
            for w in (rag or [])[:5]
        ],
        "playbooks_excerpts": {
            k: books.get(k, "")[:900]
            for k in (
                "ad_copy", "creative_archetypes", "creative_formats", "campaign_structure",
                "optimization_goal", "launch_placement", "demographics", "placements",
                "enhancements", "landing_pages", "live_context",
            )
            if books.get(k)
        },
    }
    user_prompt = (
        "Write the complete, plain-English Creative & Campaign Brief for the campaign card below using the brand's real data.\n\n"
        + json.dumps(user_ctx, ensure_ascii=False)
    )
    return system_prompt, user_prompt


def _find_campaign(store: dict, cid: str) -> tuple[dict | None, str]:
    for bucket in ("campaigns", "archived_campaigns"):
        for c in (store.get(bucket) or []):
            if c.get("id") == cid:
                return c, bucket
    return None, ""


def build_designer_brief(root: Path, body: dict) -> dict:
    """Generate (or return cached) on-demand structured Creative & Campaign Brief using Settings -> creative_briefs model."""
    root = Path(root)
    body = body or {}
    cid = _clean_str(body.get("campaign_id"))
    regenerate = bool(body.get("regenerate"))
    use_ai = True if "use_ai" not in body else bool(body.get("use_ai"))

    store = _read_json(_campaigns_path(root), {"campaigns": [], "archived_campaigns": []})
    camp, _ = _find_campaign(store, cid)
    if not camp:
        raise ValueError(f"Creative test campaign '{cid}' not found. Generate campaigns first.")

    # Instant 0ms / $0 cache hit when AI brief already exists and regenerate is False
    if camp.get("brief_md") and not regenerate and camp.get("brief_ai"):
        return {
            "ok": True,
            "cached": True,
            "campaign": camp,
            "brief_md": camp["brief_md"],
            "model": camp.get("brief_model"),
            "provider": camp.get("brief_provider"),
            "connection": camp.get("brief_connection"),
            "ai": True,
            "seconds": 0.0,
            "error": None,
        }

    site = _read_json(root / "playbooks" / "website_context.json", {})
    analysis = _read_json(_analysis_path(root), None)
    lp_summary = playbooks.landing_page_summary(root)
    rag = playbooks.retrieve_similar_copies(
        root, f"{camp.get('category_or_product', '')} {camp.get('angle', '')} {camp.get('title', '')}", k=5
    )

    brief_md = ""
    brief_ai = False
    brief_model = None
    brief_provider = None
    brief_connection = None
    brief_seconds = 0.0
    brief_error = None

    if use_ai:
        pb_bundle = playbooks.get_bundle(root)
        books = {b["id"]: b["content"][:1400] for b in (pb_bundle.get("playbooks") or [])}
        sys_p, usr_p = _build_ai_brief_prompts(camp, analysis, lp_summary, books, site, rag)
        res = models.complete(root, "creative_briefs", sys_p, usr_p, max_tokens=4500, timeout=180)
        brief_model = res.get("model")
        brief_provider = res.get("provider")
        brief_connection = res.get("connection")
        brief_seconds = res.get("seconds") or 0.0
        txt = str(res.get("text") or "").strip()
        if res.get("ok") and len(txt) >= 120:
            brief_md = txt
            brief_ai = True
        else:
            brief_error = res.get("error") or "Model returned empty brief; used structured fallback."

    if not brief_md:
        brief_md = _render_brief_md(camp, site, rag, analysis=analysis, lp_summary=lp_summary)
        brief_ai = False

    camp["brief_md"] = brief_md
    camp["brief_model"] = brief_model
    camp["brief_provider"] = brief_provider
    camp["brief_connection"] = brief_connection
    camp["brief_seconds"] = brief_seconds
    camp["brief_ai"] = brief_ai
    camp["brief_error"] = brief_error
    camp["brief_generated_at"] = datetime.now().isoformat(timespec="seconds")
    if regenerate:
        camp["gdoc_url"] = None
        camp["gdoc_id"] = None
    if camp.get("status") == "planned":
        camp["status"] = "brief_sent"

    _write_json(_campaigns_path(root), store)
    return {
        "ok": True,
        "cached": False,
        "campaign": camp,
        "brief_md": brief_md,
        "model": brief_model,
        "provider": brief_provider,
        "connection": brief_connection,
        "ai": brief_ai,
        "seconds": brief_seconds,
        "error": brief_error,
    }


# ------------------------------------------------------------------ 4. 1-Click Google Docs Export

def _inline_md_to_html(text: str) -> str:
    """Convert inline Markdown (links, bold, italic, code) to safe HTML."""
    s = _html.escape(text, quote=True)
    # Inline code first (protect content from bold/italic replacement)
    code_slots: list[str] = []

    def _stash_code(m):
        idx = len(code_slots)
        code_slots.append(
            f'<code style="background:#f3f4f6;padding:1px 5px;border-radius:3px;font-family:Consolas,monospace;font-size:0.92em;">{m.group(1)}</code>'
        )
        return f"\x00CODE{idx}\x00"

    s = re.sub(r"`([^`]+)`", _stash_code, s)
    # Markdown links [label](https://...)
    s = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        r'<a href="\2" style="color:#1a73e8;text-decoration:underline;">\1</a>',
        s,
    )
    # Bold & italic
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", s)
    # Restore code spans
    for idx, snippet in enumerate(code_slots):
        s = s.replace(f"\x00CODE{idx}\x00", snippet)
    return s


def _brief_md_to_html(title: str, md_text: str) -> str:
    """Convert structured Markdown brief into crisp, Google-Docs-friendly HTML."""
    lines = str(md_text or "").replace("\r\n", "\n").split("\n")
    blocks: list[str] = []
    i = 0
    n = len(lines)

    def _is_table_sep(line: str) -> bool:
        s = line.strip()
        return "|" in s and bool(re.fullmatch(r"[\s|:\-]+", s))

    def _split_row(line: str) -> list[str]:
        s = line.strip().strip("|")
        return [c.strip() for c in s.split("|")]

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Horizontal rule
        if re.fullmatch(r"[-*_]{3,}", stripped):
            blocks.append('<hr style="border:none;border-top:1px solid #d0d7de;margin:18px 0;">')
            i += 1
            continue

        # Headings
        hm = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if hm:
            lvl = len(hm.group(1))
            content = _inline_md_to_html(hm.group(2).strip())
            styles = {
                1: "font-size:22pt;font-weight:700;color:#111827;margin:0 0 10px 0;",
                2: "font-size:15pt;font-weight:700;color:#1f2937;margin:20px 0 8px 0;border-bottom:1px solid #e5e7eb;padding-bottom:4px;",
                3: "font-size:12pt;font-weight:700;color:#374151;margin:14px 0 6px 0;",
                4: "font-size:11pt;font-weight:700;color:#4b5563;margin:10px 0 4px 0;",
            }
            blocks.append(f'<h{lvl} style="{styles[lvl]}">{content}</h{lvl}>')
            i += 1
            continue

        # Blockquote
        if stripped.startswith(">"):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            q_html = "<br>".join(_inline_md_to_html(q) for q in q_lines if q)
            blocks.append(
                f'<blockquote style="border-left:4px solid #2563eb;margin:10px 0;padding:8px 12px;background:#f8fafc;color:#334155;">{q_html}</blockquote>'
            )
            continue

        # Pipe table
        if "|" in stripped and i + 1 < n and _is_table_sep(lines[i + 1]):
            headers = _split_row(stripped)
            i += 2
            body_rows: list[list[str]] = []
            while i < n and "|" in lines[i].strip() and lines[i].strip():
                body_rows.append(_split_row(lines[i]))
                i += 1
            th_html = "".join(
                f'<th style="border:1px solid #d0d7de;background:#f1f5f9;padding:8px 10px;text-align:left;font-weight:600;">{_inline_md_to_html(h)}</th>'
                for h in headers
            )
            tr_html_list = []
            for r in body_rows:
                tds = "".join(
                    f'<td style="border:1px solid #d0d7de;padding:8px 10px;vertical-align:top;">{_inline_md_to_html(c)}</td>'
                    for c in r
                )
                tr_html_list.append(f"<tr>{tds}</tr>")
            blocks.append(
                '<table style="border-collapse:collapse;width:100%;margin:12px 0;font-size:10.5pt;">'
                f"<thead><tr>{th_html}</tr></thead><tbody>{''.join(tr_html_list)}</tbody></table>"
            )
            continue

        # Unordered list
        if re.match(r"^[-*+]\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*[-*+]\s+", lines[i]):
                item_txt = re.sub(r"^\s*[-*+]\s+", "", lines[i]).strip()
                items.append(f'<li style="margin:4px 0;">{_inline_md_to_html(item_txt)}</li>')
                i += 1
            blocks.append(f'<ul style="margin:8px 0 12px 22px;padding:0;">{"".join(items)}</ul>')
            continue

        # Ordered list
        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                item_txt = re.sub(r"^\s*\d+\.\s+", "", lines[i]).strip()
                items.append(f'<li style="margin:4px 0;">{_inline_md_to_html(item_txt)}</li>')
                i += 1
            blocks.append(f'<ol style="margin:8px 0 12px 22px;padding:0;">{"".join(items)}</ol>')
            continue

        # Paragraph
        p_lines = []
        while i < n:
            cur = lines[i].strip()
            if (
                not cur
                or re.match(r"^#{1,4}\s+", cur)
                or cur.startswith(">")
                or re.match(r"^[-*+]\s+", cur)
                or re.match(r"^\d+\.\s+", cur)
                or re.fullmatch(r"[-*_]{3,}", cur)
                or ("|" in cur and i + 1 < n and _is_table_sep(lines[i + 1]))
            ):
                break
            p_lines.append(cur)
            i += 1
        blocks.append(
            f'<p style="margin:8px 0;line-height:1.55;">{"<br>".join(_inline_md_to_html(pl) for pl in p_lines)}</p>'
        )

    safe_title = _html.escape(title or "Creative Brief", quote=True)
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<title>{safe_title}</title>"
        "<style>body{font-family:Arial,Helvetica,sans-serif;font-size:11pt;color:#111827;max-width:860px;margin:24px auto;line-height:1.55;}</style>"
        f"</head><body>{''.join(blocks)}</body></html>"
    )


def export_brief_gdoc(root: Path, body: dict) -> dict:
    """Export a campaign's brief to Google Docs via gdrive CLI, or return clean styled HTML for instant docs.new paste."""
    root = Path(root)
    body = body or {}
    cid = _clean_str(body.get("campaign_id"))
    force_new = bool(body.get("force_new"))

    store = _read_json(_campaigns_path(root), {"campaigns": [], "archived_campaigns": []})
    camp, _ = _find_campaign(store, cid)
    if not camp:
        raise ValueError(f"Creative test campaign '{cid}' not found.")

    if not camp.get("brief_md"):
        build_designer_brief(root, {"campaign_id": cid, "use_ai": bool(body.get("use_ai", False))})
        store = _read_json(_campaigns_path(root), {"campaigns": [], "archived_campaigns": []})
        camp, _ = _find_campaign(store, cid)

    doc_title = f"Creative Brief - {camp.get('title') or cid}"
    if camp.get("gdoc_url") and not force_new:
        return {
            "ok": True,
            "mode": "google_doc",
            "url": camp["gdoc_url"],
            "doc_id": camp.get("gdoc_id"),
            "title": doc_title,
            "reused": True,
        }

    brief_md = str(camp.get("brief_md") or "")
    html_doc = _brief_md_to_html(doc_title, brief_md)

    safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", doc_title).strip("-")[:72] or cid
    exp_dir = _studio_dir(root) / "exports"
    exp_dir.mkdir(parents=True, exist_ok=True)
    html_path = exp_dir / f"{safe_slug}.html"
    html_path.write_text(html_doc, encoding="utf-8")

    folder_id = _clean_str(body.get("folder_id")) or _clean_str(
        models._env(root).get("GOOGLE_DRIVE_BRIEF_FOLDER_ID")
    )
    gdrive_bin = shutil.which("gdrive")
    gdrive_err = None

    if gdrive_bin:
        cmd = [
            gdrive_bin, "mutate", "upload", str(html_path),
            "--mime-type", "application/vnd.google-apps.document",
            "--json",
        ]
        if folder_id:
            cmd.extend(["--parent", folder_id])
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace"
            )
            if proc.returncode == 0 and (proc.stdout or "").strip():
                parsed = _extract_json_obj(proc.stdout)
                if isinstance(parsed, dict):
                    fobj = parsed.get("file") if isinstance(parsed.get("file"), dict) else parsed
                    doc_id = _clean_str(fobj.get("id") or parsed.get("id"))
                    web_url = _clean_url(fobj.get("webViewLink") or parsed.get("webViewLink") or fobj.get("url"))
                    if doc_id or web_url:
                        url = web_url or f"https://docs.google.com/document/d/{doc_id}/edit"
                        camp["gdoc_url"] = url
                        camp["gdoc_id"] = doc_id or None
                        camp["gdoc_exported_at"] = datetime.now().isoformat(timespec="seconds")
                        _write_json(_campaigns_path(root), store)
                        return {
                            "ok": True,
                            "mode": "google_doc",
                            "url": url,
                            "doc_id": doc_id or None,
                            "title": doc_title,
                            "reused": False,
                        }
                gdrive_err = "Unexpected response from gdrive CLI."
            else:
                gdrive_err = _clean_str(proc.stderr or proc.stdout, 200) or f"gdrive exited with code {proc.returncode}"
        except Exception as exc:
            gdrive_err = str(exc)[:200]

    return {
        "ok": True,
        "mode": "clipboard_and_docs_new",
        "url": "https://docs.new",
        "html": html_doc,
        "markdown": brief_md,
        "title": doc_title,
        "note": (
            "Google Drive CLI is not connected in this desktop session — formatted brief HTML is ready to copy & paste "
            "directly into Google Docs (docs.new) with full formatting preserved."
        ),
        **({"gdrive_error": gdrive_err} if gdrive_err else {}),
    }


# ------------------------------------------------------------------ 5. Lifecycle Status & Auto-Replenishment

def _generate_replacements(
    root: Path,
    *,
    n: int,
    objective: str,
    avoid_titles: set[str],
    focus_note: str = "",
    start_rank: int = 1,
    use_ai: bool = True,
) -> list[dict]:
    """Generate n fresh non-duplicate campaign ideas (AI-first when configured, deterministic fallback otherwise)."""
    n = max(1, min(5, int(n)))
    analysis = _read_json(_analysis_path(root), None)
    if not analysis:
        analysis = analyze_historical_creatives(root)

    evn = playbooks.existing_vs_new_summary(root)
    lp_summary = playbooks.landing_page_summary(root)
    ref_pool = _fetch_reference_creatives(root, limit=40)
    d = launch.defaults(root)
    base_budget = int((d.get("campaign") or {}).get("daily_budget") or 5000)

    opt_text = {
        "roas": "Maximize ROAS",
        "poas": "Maximize Profit Margin (POAS)",
        "gp_per_order": "Maximize Gross Profit per Order (higher-AOV / higher-margin categories & bundles)",
    }.get(objective, "Maximize ROAS")

    raw_picks: list[dict] = []
    seen = {t.strip().lower() for t in avoid_titles if t}

    if use_ai:
        pb_bundle = playbooks.get_bundle(root)
        books = {b["id"]: b["content"][:1200] for b in (pb_bundle.get("playbooks") or [])}
        prompt = _build_campaigns_prompt(
            n, opt_text, focus_note, base_budget, evn, lp_summary, analysis, books,
            avoid_titles=sorted(seen), prices=current_prices(root), never_allowed=never_allowed_rules(root),
        )
        res, _ = _call_analysis_json(root, prompt, timeout=55, max_tokens=4500)
        if isinstance(res, dict) and isinstance(res.get("campaigns"), list):
            for c in res["campaigns"]:
                if not isinstance(c, dict):
                    continue
                tl = _clean_str(c.get("title")).lower()
                if tl and tl not in seen:
                    seen.add(tl)
                    raw_picks.append(c)
                    if len(raw_picks) >= n:
                        break

    if len(raw_picks) < n:
        blueprints = _deterministic_blueprints(
            root, analysis, evn, lp_summary, base_budget, objective=objective, focus_note=focus_note
        )
        for bp in blueprints:
            if len(raw_picks) >= n:
                break
            tl = _clean_str(bp.get("title")).lower()
            if tl and tl not in seen:
                seen.add(tl)
                raw_picks.append(bp)

        # If all 24 base titles were somehow already used, mint fresh numbered variations cleanly
        variant = 2
        while len(raw_picks) < n:
            bp = dict(blueprints[(len(raw_picks) + variant) % len(blueprints)])
            base_t = _clean_str(bp.get("title"), 76)
            new_t = f"{base_t} (Wave {variant})"
            variant += 1
            if new_t.lower() not in seen:
                bp["title"] = new_t
                seen.add(new_t.lower())
                raw_picks.append(bp)

    now = datetime.now().isoformat(timespec="seconds")
    return [
        _normalize_campaign(
            root, c, rank=start_rank + idx, objective=objective, base_budget=base_budget, ref_pool=ref_pool, now=now
        )
        for idx, c in enumerate(raw_picks[:n])
    ]


def _rerank(campaigns: list[dict]) -> None:
    for idx, c in enumerate(campaigns, 1):
        c["rank"] = idx


def update_campaign_status(root: Path, body: dict) -> dict:
    """Move a campaign to launched/dismissed (archiving + auto-replenishing 1 fresh idea) or restore it to planned."""
    root = Path(root)
    body = body or {}
    cid = _clean_str(body.get("campaign_id"))
    status = _clean_str(body.get("status")).lower()
    if status not in ("launched", "dismissed", "planned"):
        raise ValueError("Status must be one of: 'launched', 'dismissed', 'planned'.")
    auto_replenish = True if "auto_replenish" not in body else bool(body.get("auto_replenish"))
    use_ai = True if "use_ai" not in body else bool(body.get("use_ai"))

    store = _read_json(_campaigns_path(root), {"campaigns": [], "archived_campaigns": []})
    active: list[dict] = list(store.get("campaigns") or [])
    archived: list[dict] = list(store.get("archived_campaigns") or [])
    now = datetime.now().isoformat(timespec="seconds")
    objective = str(store.get("objective") or "roas")
    focus_note = str(store.get("focus_note") or "")

    replacement = None
    target_camp = None

    if status in ("launched", "dismissed"):
        act_idx = next((i for i, c in enumerate(active) if c.get("id") == cid), None)
        if act_idx is not None:
            target_camp = active.pop(act_idx)
            target_camp["status"] = status
            target_camp["status_updated_at"] = now
            archived.insert(0, target_camp)
            _rerank(active)
            if auto_replenish:
                avoid = {_clean_str(c.get("title")).lower() for c in active + archived if c.get("title")}
                reps = _generate_replacements(
                    root,
                    n=1,
                    objective=objective,
                    avoid_titles=avoid,
                    focus_note=focus_note,
                    start_rank=len(active) + 1,
                    use_ai=use_ai,
                )
                if reps:
                    replacement = reps[0]
                    active.append(replacement)
                    _rerank(active)
        else:
            arch_camp = next((c for c in archived if c.get("id") == cid), None)
            if not arch_camp:
                raise ValueError(f"Creative test campaign '{cid}' not found.")
            target_camp = arch_camp
            target_camp["status"] = status
            target_camp["status_updated_at"] = now
    else:
        # Restore to active queue ('planned')
        arch_idx = next((i for i, c in enumerate(archived) if c.get("id") == cid), None)
        if arch_idx is not None:
            target_camp = archived.pop(arch_idx)
            target_camp["status"] = "planned"
            target_camp["status_updated_at"] = now
            active.append(target_camp)
            _rerank(active)
        else:
            act_camp = next((c for c in active if c.get("id") == cid), None)
            if not act_camp:
                raise ValueError(f"Creative test campaign '{cid}' not found.")
            target_camp = act_camp
            target_camp["status"] = "planned"
            target_camp["status_updated_at"] = now

    store["campaigns"] = active
    store["archived_campaigns"] = archived
    store["count"] = len(active)
    _write_json(_campaigns_path(root), store)
    return {
        "ok": True,
        "campaign": target_camp,
        "replacement": replacement,
        "campaigns": active,
        "archived_campaigns": archived,
    }


def replenish_campaigns(root: Path, body: dict | None = None) -> dict:
    """Top up active campaigns with 1..5 fresh non-duplicate ideas (or up to target_total, max 5 added per call)."""
    root = Path(root)
    body = body or {}
    use_ai = True if "use_ai" not in body else bool(body.get("use_ai"))

    store = _read_json(_campaigns_path(root), {"campaigns": [], "archived_campaigns": []})
    active: list[dict] = list(store.get("campaigns") or [])
    archived: list[dict] = list(store.get("archived_campaigns") or [])
    objective = str(body.get("objective") or store.get("objective") or "roas")
    focus_note = str(body.get("note") or store.get("focus_note") or "")

    if body.get("target_total") is not None and body.get("count") is None:
        try:
            tgt = max(5, min(20, int(body.get("target_total"))))
        except (TypeError, ValueError):
            tgt = 18
        add_n = max(0, min(5, tgt - len(active)))
    else:
        try:
            add_n = max(1, min(5, int(body.get("count") or 1)))
        except (TypeError, ValueError):
            add_n = 1

    added: list[dict] = []
    if add_n > 0:
        avoid = {_clean_str(c.get("title")).lower() for c in active + archived if c.get("title")}
        added = _generate_replacements(
            root,
            n=add_n,
            objective=objective,
            avoid_titles=avoid,
            focus_note=focus_note,
            start_rank=len(active) + 1,
            use_ai=use_ai,
        )
        active.extend(added)
        _rerank(active)
        store["campaigns"] = active
        store["archived_campaigns"] = archived
        store["count"] = len(active)
        if not store.get("generated_at"):
            store["generated_at"] = datetime.now().isoformat(timespec="seconds")
        _write_json(_campaigns_path(root), store)

    return {
        "ok": True,
        "added": added,
        "campaigns": active,
        "archived_campaigns": archived,
    }


# ------------------------------------------------------------------ 6. Closed-Loop Creative Drop-In -> Autonomous Launch

def attach_and_plan(root: Path, body: dict) -> dict:
    """Drop finished creative(s) or Drive link directly onto a Creative Studio campaign card ->
    runs Autonomous Launch pre-loaded with 100% of that campaign's avatar, script, ABO/CBO, Existing-vs-New & LP context."""
    root = Path(root)
    body = body or {}
    cid = _clean_str(body.get("campaign_id"))
    uploads = list(body.get("uploads") or [])
    drive_url = _clean_str(body.get("drive_url"))
    store = _read_json(_campaigns_path(root), {"campaigns": [], "archived_campaigns": []})
    camp, _ = _find_campaign(store, cid)
    if not camp:
        raise ValueError(f"Creative test campaign '{cid}' not found.")

    av = camp.get("avatar") or {}
    sc = camp.get("bare_bones_script") or {}
    lp = camp.get("suggested_landing_page") if isinstance(camp.get("suggested_landing_page"), dict) else {}
    lp_url = _clean_url(body.get("destination_url") or lp.get("url"))

    age_s = str(av.get("age_range") or "25-54")
    gen_s = f"{av.get('gender', 'women')} only" if av.get("gender") in ("women", "men") else "all genders"
    mode_s = f"add to existing campaign {camp.get('target_campaign_name') or ''}" if camp.get("launch_mode") == "existing_campaign" else "new campaign"
    lp_note = f" Destination LP: {lp_url} ({lp.get('lp_type_label') or ''})." if lp_url else ""
    context_note = (
        f"Creative Studio Campaign '{camp['title']}' ({camp['category_or_product']}, Track: {camp.get('strategy_track') or 'Strategy Test'}). "
        f"Use {camp.get('budget_level', 'CBO')}, {mode_s}, target {gen_s} ages {age_s}. "
        f"Angle: {camp.get('angle', '')}. Hook: {sc.get('hook_0_3s', '')}. "
        f"Avatar psychographics: {av.get('psychographics', '')}{lp_note}"
    )

    plan_payload = {
        "uploads": uploads,
        "drive_url": drive_url,
        "n_primary": int(body.get("n_primary") or 5),
        "n_headlines": int(body.get("n_headlines") or 5),
        "optimize_for": camp.get("objective") or "roas",
        "note": context_note,
        "studio_context": camp,
    }
    if lp_url:
        plan_payload["destination_url"] = lp_url

    plan = launch_studio.autonomous_plan(root, plan_payload)

    camp["status"] = "creative_ready"
    camp["uploaded_files"] = list(dict.fromkeys((camp.get("uploaded_files") or []) + [s.get("upload") for s in (plan.get("scans") or []) if s.get("upload")]))
    camp["last_planned_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(_campaigns_path(root), store)
    return {"ok": True, "campaign": camp, "proposal": plan}


def get_state(root: Path) -> dict:
    """Return latest analysis, active & archived campaigns, Existing-vs-New, Playbook #13 LP summary & Settings model choices."""
    root = Path(root)
    analysis = _read_json(_analysis_path(root), None)
    store = _read_json(_campaigns_path(root), {"campaigns": [], "archived_campaigns": [], "generated_at": None})
    evn = playbooks.existing_vs_new_summary(root)
    lp_summary = playbooks.landing_page_summary(root)
    return {
        "analysis": analysis,
        "campaigns": store.get("campaigns") or [],
        "archived_campaigns": store.get("archived_campaigns") or [],
        "generated_at": store.get("generated_at"),
        "objective": store.get("objective") or "roas",
        "generation_model": store.get("generation_model"),
        "existing_vs_new": evn,
        "landing_pages": lp_summary,
        "models": {
            "brief": models.choice(root, "creative_briefs"),
            "analysis": models.creative_analysis_choice(root),
        },
    }


# ------------------------------------------------------------------ routes

@route_get("desk/studio/state")
def _r_studio_state(root, q, ctx):
    return get_state(root)


_r_studio_state.nocache = True


@route_post("desk/studio/analyze", role="owner")
def _r_studio_analyze(root, body, ctx):
    return analyze_historical_creatives(root, body or {})


@route_post("desk/studio/generate", role="owner")
def _r_studio_generate(root, body, ctx):
    return generate_test_campaigns(root, body or {})


@route_post("desk/studio/brief", role="owner")
def _r_studio_brief(root, body, ctx):
    return build_designer_brief(root, body or {})


@route_post("desk/studio/export_gdoc", role="owner")
def _r_studio_export_gdoc(root, body, ctx):
    return export_brief_gdoc(root, body or {})


@route_post("desk/studio/status", role="owner")
def _r_studio_status(root, body, ctx):
    return update_campaign_status(root, body or {})


@route_post("desk/studio/replenish", role="owner")
def _r_studio_replenish(root, body, ctx):
    return replenish_campaigns(root, body or {})


@route_post("desk/studio/attach", role="owner")
def _r_studio_attach(root, body, ctx):
    return attach_and_plan(root, body or {})
