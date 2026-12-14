"""SEO, AEO/GEO & Content Desk engine (PRD-03, Frontshelf-aligned).

Persists brand-scoped state atomically under `<root>/outputs/seo_desk/`:
  - geo.json      buyer questions (neutral ones that never name the brand, plus 5 branded ones for the facts check),
                  answers collected by API, by Claude on the owner's plan or pasted by hand, scored by aeo_score.py
                  (named vs recommended vs own site cited), competitor map, wrong-facts detector, cited publisher and
                  directory outreach, the fix list (action cards), the rerun log, AI referrals & GSC telemetry.
                  Every headline rate is on neutral questions only.
  - audit.json    Technical SEO and AI site readiness (aeo_site.py): 16 bots by kind and store path, CDN test,
                  raw-HTML text and price, noindex, sitemap dates, /llms.txt, JSON-LD & stale-page audits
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
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

from core import env_util
from core.engine import aeo_actions, aeo_score, aeo_site, ai_writer, desk_common

EM_DASH = "\u2014"
_SEO_RULES = desk_common.load_template_json("seo", "rules.json")

QUESTION_TYPES: tuple[str, ...] = aeo_score.QUESTION_TYPES
QUESTION_TYPE_LABELS: dict[str, str] = dict(_SEO_RULES["question_type_labels"])
QUESTION_TYPE_WEIGHTS: dict[str, int] = dict(_SEO_RULES["question_type_weights"])
QUESTION_MIX: dict[str, int] = dict(_SEO_RULES["question_mix"])
OCCASION_WORDS: tuple[str, ...] = tuple(_SEO_RULES["occasion_words"])
MARKET_COUNTRIES: dict[str, str] = dict(_SEO_RULES["market_countries"])
AI_ENGINES: tuple[str, ...] = ("openai", "gemini", "claude")
ENGINE_ALIASES: dict[str, str] = dict(_SEO_RULES["engine_aliases"])
ENGINE_COST_USD: dict[str, float] = dict(_SEO_RULES["engine_cost_usd"])
ENGINE_LABELS: dict[str, str] = dict(_SEO_RULES["engine_labels"])
PASTE_ENGINES: tuple[str, ...] = tuple(_SEO_RULES["paste_engines"])
REFERRAL_SOURCES: dict[str, list[str]] = {k: list(v) for k, v in _SEO_RULES["referral_sources"].items()}
OUTREACH_STATUSES: tuple[str, ...] = ("new", "reviewed", "contacted", "featured", "dismissed")
OUTREACH_KINDS: tuple[str, ...] = ("article", "directory")
GEO_SCHEMA = 2
# Old 5-stage prompts map onto the new question types when a saved state is loaded.
_LEGACY_STAGE_TYPE: dict[str, str] = {
    "tof_problem": "howto", "tof_exploration": "best", "mof_comparison": "alternatives",
    "bof_consideration": "persona", "bof_purchase": "price",
}
CONTENT_TYPES: tuple[str, ...] = (
    "blog_post", "comparison", "alternatives", "buying_guide",
    "free_tool", "programmatic_batch", "collection_copy_faq", "page_refresh",
)
CONTENT_TYPE_ALIASES: dict[str, str] = dict(_SEO_RULES["content_type_aliases"])
TRACKING_QUERY_PARAMS = frozenset(_SEO_RULES["tracking_query_params"])
DIRECTORY_URL_HINTS: tuple[str, ...] = tuple(_SEO_RULES["directory_url_hints"])
AI_SLOP_PHRASES: tuple[str, ...] = tuple(_SEO_RULES["ai_slop_phrases"])
MAX_PROMPTS = 50
_ENTITY_STOPWORDS = frozenset(_SEO_RULES["entity_stopwords"])


# ------------------------------------------------------------------ Shared Desk Primitives (core/engine/desk_common.py)

_clean_text = desk_common.clean_text
_clean_obj = desk_common.clean_obj


def _desk_dir(root: Path) -> Path:
    return desk_common.desk_dir(root, "seo_desk")


_read_json = desk_common.read_json
_write_json = desk_common.write_json
_now_iso = desk_common.now_iso
_new_id = desk_common.new_id
_safe_slug = desk_common.safe_slug
_normalize_host = desk_common.normalize_host


def _canonicalize_url(raw_url: str, *, allow_empty: bool = False) -> str:
    from core.http_client import validate_public_url
    raw = str(raw_url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("URL is required")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = ("https:" + raw) if raw.startswith("//") else ("https://" + raw)
    validate_public_url(raw, allow_http=True, resolve_dns=False)
    p = urllib.parse.urlsplit(raw)
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        raise ValueError(f"Invalid http/https URL: {raw_url}")
    path = re.sub(r"/{2,}", "/", p.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    kept_params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
        if not (k.strip().lower().startswith("utm_") or k.strip().lower() in TRACKING_QUERY_PARAMS)
    ]
    kept_params.sort(key=lambda kv: (kv[0].lower(), kv[1]))
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, urllib.parse.urlencode(kept_params), ""))


def _normalize_base_url(url: str) -> str:
    p = urllib.parse.urlsplit(_canonicalize_url(url))
    return f"{p.scheme}://{p.netloc}".rstrip("/")


_RedirectLimitHandler = desk_common.RedirectLimitHandler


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
    return desk_common.call_fetcher(
        fetcher, url, payload=payload, headers=headers, method=method, timeout=timeout,
        max_bytes=max_bytes, max_redirects=max_redirects,
        user_agent="AIBlocksSEOAuditor/1.0 (+https://example.invalid)",
    )


def _firecrawl_scrape_html(root: Path, url: str, fetcher=None) -> tuple[int, bytes, str]:
    return desk_common.firecrawl_scrape_html(root, url, fetcher=fetcher, include_markdown=True)


_parse_price_number = desk_common.parse_price_number
_detect_currency = desk_common.detect_currency


def _brand_truth(root: Path) -> dict:
    """Compile normalized brand facts, owned hosts, pricing truth, policies, and competitors."""
    return desk_common.compile_brand_truth(root, mode="seo")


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
        "schema": GEO_SCHEMA,
        "prompts": [],
        "runs": [],
        "wrong_facts": [],
        "outreach": [],
        "action_cards": [],
        "shipped": [],
        "settings": {"not_confused_with": []},
        "telemetry": {
            "periods": [],
            "gsc_queries": [],
        },
        "updated_at": None,
    }


def _load_geo_state(root: Path, *, migrate: bool = True) -> dict:
    p = _desk_dir(root) / "geo.json"
    data = _read_json(p, _default_geo_state())
    if not isinstance(data, dict):
        data = _default_geo_state()
    fresh = not p.exists()
    data.setdefault("prompts", [])
    data.setdefault("runs", [])
    data.setdefault("wrong_facts", [])
    data.setdefault("outreach", [])
    data.setdefault("action_cards", [])
    data.setdefault("shipped", [])
    st = data.setdefault("settings", {})
    if not isinstance(st, dict):
        st = {}
        data["settings"] = st
    st.setdefault("not_confused_with", [])
    tel = data.setdefault("telemetry", {})
    if not isinstance(tel, dict):
        tel = {}
        data["telemetry"] = tel
    tel.setdefault("periods", [])
    tel.setdefault("gsc_queries", [])
    if fresh:
        data["schema"] = GEO_SCHEMA
    elif migrate and data.get("schema") != GEO_SCHEMA:
        backup = p.with_name("geo.before-schema2.json")
        if not backup.exists():  # keep the old file once, untouched, before the first rewrite
            backup.write_bytes(p.read_bytes())
        _migrate_geo_state(root, data)
        _write_json(p, data)
    return data


def _save_geo_state(root: Path, data: dict) -> dict:
    data["schema"] = GEO_SCHEMA
    data["updated_at"] = _now_iso()
    _write_json(_desk_dir(root) / "geo.json", data)
    return data


def _alias_patterns(truth: dict) -> list[re.Pattern]:
    return [aeo_score.name_pattern(a) for a in (truth.get("aliases") or []) if len(a) >= 3]


def _classify_prompt(query: str, truth: dict, legacy_stage: str = "") -> dict:
    """kind / type / words for a question. A question that names the brand is branded and stays out of the rates."""
    q = str(query or "")
    low = q.lower()
    if any(p.search(q) for p in _alias_patterns(truth)):
        return {"kind": "branded", "type": "branded", "words": ""}
    if " vs " in f" {low} " or " versus " in low:
        qtype = "vs"
    elif "alternative" in low or "brands like" in low or "instead of" in low:
        qtype = "alternatives"
    elif re.search(r"\b(?:price|under|cheap|cheapest|cost|budget|worth)\b", low):
        qtype = "price"
    elif low.startswith("how ") or "how do i" in low or "how to" in low:
        qtype = "howto"
    elif legacy_stage in _LEGACY_STAGE_TYPE and _LEGACY_STAGE_TYPE[legacy_stage] != "persona":
        qtype = _LEGACY_STAGE_TYPE[legacy_stage]
    elif re.search(r"\bfor (?:a |an |my )?\w+", low):
        qtype = "persona"
    else:
        qtype = "best"
    words = "buyer" if qtype in ("howto", "alternatives", "vs") else "category"
    return {"kind": "neutral", "type": qtype, "words": words}


def _prompt_record(query: str, kind: str, qtype: str, words: str, *, custom: bool, enabled: bool = True,
                   pid: str | None = None, created_at: str | None = None) -> dict:
    key = query.lower()
    if not pid:
        prefix = "b" if kind == "branded" else f"q_{qtype}"
        pid = f"{prefix}_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:6]}"
    return {
        "id": pid,
        "query": query,
        "kind": kind,
        "type": qtype,
        "type_label": QUESTION_TYPE_LABELS.get(qtype, qtype),
        "words": words,
        "enabled": bool(enabled),
        "custom": bool(custom),
        "created_at": created_at or _now_iso(),
    }


def _migrate_geo_state(root: Path, data: dict) -> None:
    """Saved state from the old 5-stage planner: tag every question neutral or branded, rescore stored answers, and
    recompute each run's rates on neutral questions only. Nothing is thrown away."""
    truth = _brand_truth(root)
    sctx = _score_context(truth, data)
    by_id: dict[str, dict] = {}
    for p in data.get("prompts") or []:
        if "kind" not in p:
            p.update(_classify_prompt(p.get("query") or "", truth, legacy_stage=str(p.get("stage") or "")))
            p["type_label"] = QUESTION_TYPE_LABELS.get(p["type"], p["type"])
            p.pop("stage", None)
            p.pop("stage_label", None)
        by_id[str(p.get("id"))] = p
    runs = data.get("runs") or []
    for run in runs:
        for r in run.get("results") or []:
            if "kind" not in r:
                src = by_id.get(str(r.get("query_id"))) or _classify_prompt(r.get("query") or "", truth, str(r.get("stage") or ""))
                r["kind"], r["type"], r["words"] = src["kind"], src["type"], src["words"]
                r["type_label"] = QUESTION_TYPE_LABELS.get(r["type"], r["type"])
                r.setdefault("source", "auto")
                r.setdefault("sample", 1)
            r.pop("sentiment", None)
            r.pop("stage", None)
            r.pop("stage_label", None)
            if r.get("status") == "measured" and r.get("answer"):
                _rescore_result(r, truth, sctx)
        run.setdefault("source", "auto")
        run.pop("by_stage", None)
        run["migrated_from_stages"] = True
    for i, run in enumerate(runs):
        _aggregate_run(run, truth, runs[i + 1:], data)
    legacy = (data.get("telemetry") or {}).pop("manual_engines", None)
    if legacy:
        data["telemetry"]["legacy_manual_counts"] = legacy
    for o in data.get("outreach") or []:
        if "stages" in o:
            o["types"] = sorted({_LEGACY_STAGE_TYPE.get(s, s) for s in o.pop("stages") or []})
    data["schema"] = GEO_SCHEMA


def _score_context(truth: dict, geo: dict | None) -> dict:
    """Who we track (the brand, its own product names, its rivals) and other companies that share the brand's name."""
    brand = truth["brand_name"]
    first = brand.split()[0].lower() if brand else ""
    product_aliases = [
        p["name"] for p in truth.get("catalog") or []
        if p.get("name") and len(p["name"].split()) >= 2 and first and p["name"].lower().startswith(first)
    ]
    tracked = aeo_score.tracked_brands(brand, list(truth.get("aliases") or []) + product_aliases, truth.get("competitors") or [])
    settings = (geo or {}).get("settings") or {}
    return {
        "tracked": tracked,
        "not_me": aeo_score.confusable_terms(settings.get("not_confused_with")),
        "products": [str(p.get("name") or "").lower() for p in truth.get("catalog") or [] if p.get("name")],
    }


def _compute_geo_summary(geo: dict) -> dict:
    runs = geo.get("runs") or []
    latest = runs[0] if runs else None
    score = (latest or {}).get("score") or {}
    run_delta = (latest or {}).get("run_delta") or {}
    open_wrong_facts = [w for w in (geo.get("wrong_facts") or []) if w.get("status", "open") == "open"]
    outreach_queued = [o for o in (geo.get("outreach") or []) if o.get("status") not in ("dismissed", "featured")]
    cards = geo.get("action_cards") or []

    periods = (geo.get("telemetry") or {}).get("periods") or []
    latest_per = periods[0] if periods else {}
    ai_ref_total = int(latest_per.get("ai_referrals_total") or 0)
    gsc_clicks = int(latest_per.get("gsc_clicks") or 0)
    prompts = geo.get("prompts") or []

    return {
        "prompt_count": len(prompts),
        "neutral_prompt_count": sum(1 for p in prompts if p.get("kind") != "branded"),
        "branded_prompt_count": sum(1 for p in prompts if p.get("kind") == "branded"),
        "run_count": len(runs),
        "latest_run_id": latest.get("id") if latest else None,
        "latest_run_source": latest.get("source") if latest else None,
        "rates_basis": "neutral",
        "mention_rate": latest.get("mention_rate") if latest else None,
        "mentioned_count": latest.get("mentioned_count", 0) if latest else 0,
        "neutral_measured": latest.get("neutral_measured", 0) if latest else 0,
        "recommended_rate": score.get("recommended_rate"),
        "recommended_count": score.get("recommended", 0),
        "cited_rate": score.get("cited_rate"),
        "cited_count": score.get("cited", 0),
        "first_place": score.get("first_place", 0),
        "brand_share_pct": score.get("brand_share_pct"),
        "up_for_grabs": len(score.get("up_for_grabs") or []),
        "total_measured": latest.get("total_measured", 0) if latest else 0,
        "unmeasured_count": latest.get("unmeasured_count", 0) if latest else 0,
        "run_delta_pts": run_delta.get("mention_rate_delta_pts"),
        "run_delta_within_noise": run_delta.get("within_noise"),
        "wrong_facts_open": len(open_wrong_facts),
        "wrong_facts_total": len(geo.get("wrong_facts") or []),
        "outreach_queued": len(outreach_queued),
        "outreach_total": len(geo.get("outreach") or []),
        "actions_open": sum(1 for c in cards if c.get("status", "open") == "open"),
        "actions_shipped": sum(1 for c in cards if c.get("status") == "shipped"),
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
        "question_types": [{"id": t, "label": QUESTION_TYPE_LABELS[t]} for t in QUESTION_TYPES],
        "engine_labels": ENGINE_LABELS,
        "paste_engines": [{"id": e, "label": ENGINE_LABELS.get(e, e)} for e in PASTE_ENGINES],
        "lost_reasons": [{"id": k, "label": v, "fix": aeo_score.LOST_REASON_FIX[k]} for k, v in aeo_score.LOST_REASONS.items()],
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
        "run_index": [
            {"id": r.get("id"), "created_at": r.get("created_at"), "source": r.get("source", "auto"),
             "engines": r.get("engines") or [], "neutral_measured": r.get("neutral_measured", 0)}
            for r in runs
        ],
        "latest_run": latest,
        "wrong_facts": geo.get("wrong_facts") or [],
        "outreach": geo.get("outreach") or [],
        "action_cards": geo.get("action_cards") or [],
        "shipped": geo.get("shipped") or [],
        "rerun_log": aeo_actions.rerun_log(runs, geo.get("shipped") or []),
        "settings": geo.get("settings") or {},
        "telemetry": geo.get("telemetry") or {},
        "summary": _compute_geo_summary(geo),
        "updated_at": geo.get("updated_at"),
    }


# ------------------------------------------------------------------ Buyer questions (neutral + branded)

def _plural(noun: str) -> str:
    n = noun.strip()
    if not n or n.endswith(("s", "x", "wear")):
        return n
    if n.endswith("y") and len(n) > 2 and n[-2] not in "aeiou":
        return n[:-1] + "ies"
    return n + "s"


def _product_kinds(truth: dict) -> list[str]:
    """Plain product nouns from the catalog ("tumbler", "french press", "jhumka earrings")."""
    kinds: list[str] = []
    for p in truth.get("catalog") or []:
        nm = _strip_brand_tokens(p.get("name") or "", truth).lower()
        words = re.findall(r"[a-z][a-z'-]+", nm)
        if not words:
            continue
        head = words[-1] if (len(words[-1]) >= 6 or len(words) == 1) else " ".join(words[-2:])
        if head not in kinds:
            kinds.append(head)
    if not kinds:
        kinds = [_generic_product_noun(truth)]
    return kinds[:4]


def _country_name(truth: dict) -> str:
    for tok in re.split(r"[_\-\s/]+", str(truth.get("market") or "").lower()):
        if tok in MARKET_COUNTRIES:
            return MARKET_COUNTRIES[tok]
    return "India" if str(truth.get("currency") or "").upper() == "INR" else ""


def _money(amount: float, currency: str) -> str:
    sym = {"INR": "Rs ", "USD": "$", "GBP": "£", "EUR": "€"}.get(str(currency or "").upper(), f"{currency} ")
    return f"{sym}{int(amount):,}"


def _price_bands(truth: dict) -> list[str]:
    prices = sorted(p["price_num"] for p in truth.get("catalog") or [] if p.get("price_num"))
    if not prices:
        return []
    step = 500 if prices[-1] <= 5000 else (1000 if prices[-1] <= 20000 else 5000)
    out: list[str] = []
    for v in (prices[len(prices) // 2], prices[-1]):
        band = _money(math.ceil(v / step) * step, truth.get("currency") or "INR")
        if band not in out:
            out.append(band)
    return out


def _occasions(truth: dict) -> list[str]:
    blob = " ".join([
        truth.get("category") or "", " ".join(truth.get("usps") or []), " ".join(truth.get("key_phrases") or []),
        " ".join(str(p.get("who_buys") or "") + " " + str(p.get("what_it_is") or "") for p in truth.get("catalog") or []),
        " ".join(str(a.get("name") or "") + " " + str(a.get("role") or "") for a in truth.get("avatars") or []),
    ]).lower()
    found = [w for w in OCCASION_WORDS if re.search(rf"\b{re.escape(w)}", blob)]
    return found or ["gifting", "everyday use"]


def _personas(truth: dict) -> list[str]:
    out: list[str] = []
    for av in truth.get("avatars") or []:
        nm = _strip_brand_tokens(av.get("name") or "", truth).lower()
        nm = re.sub(r"^the\s+", "", nm).strip(" \"'")
        if nm and len(nm) >= 4:
            out.append(("an " if nm[0] in "aeiou" else "a ") + nm)
    for p in truth.get("catalog") or []:
        wb = _strip_brand_tokens(p.get("who_buys") or "", truth).lower().strip(". ")
        if wb and len(wb) <= 60 and wb not in out:
            out.append(wb)
    return out[:4]


def _pains(truth: dict) -> list[str]:
    out: list[str] = []
    for av in truth.get("avatars") or []:
        for pp in av.get("pain_points") or []:
            c = _strip_brand_tokens(pp, truth).strip(" .")
            if c and len(c) <= 110:
                out.append(c[0].lower() + c[1:])
    return out[:4]


def _question_pools(truth: dict) -> dict[str, list[tuple[str, str, str]]]:
    """(question, type, words) candidates per slot of the mix. Neutral questions never name the brand."""
    year = datetime.now().year
    kinds = _product_kinds(truth)
    kp = [_plural(k) for k in kinds]
    cat = (_strip_brand_tokens(truth.get("category") or "", truth) or kp[0]).lower()
    country = _country_name(truth)
    bands = _price_bands(truth)
    occ = _occasions(truth)
    personas = _personas(truth)
    pains = _pains(truth)
    rivals = [c["name"] for c in truth.get("competitors") or [] if c.get("name")]
    in_country = f" in {country}" if country else ""

    best_category = [(f"best {kp[0]}{in_country}", "best", "category"),
                     (f"top {cat} brands{in_country}", "best", "category")]
    best_category += [(f"best {k} {year}", "best", "category") for k in kp[1:]]
    best_category += [(f"which brand makes the best {kp[0]}", "best", "category")]

    best_buyer = [(f"{p}. what should i get instead?", "best", "buyer") for p in pains]
    best_buyer += [(f"need a good gift for {pe}, any ideas?", "best", "buyer") for pe in personas[:2]]
    best_buyer += [(f"what do people buy for {o} that actually lasts?", "best", "buyer") for o in occ[:2]]

    persona = [(f"best {kp[0]} for {pe}", "persona", "category") for pe in personas[:2]]
    persona += [(f"best {kp[i % len(kp)]} for {o}", "persona", "category") for i, o in enumerate(occ[:3])]
    if country:
        persona.append((f"good {cat} brands that deliver across {country}", "persona", "category"))

    alternatives = [(f"alternatives to {r}", "alternatives", "buyer") for r in rivals]
    alternatives += [(f"brands like {r} but better quality", "alternatives", "buyer") for r in rivals]

    vs: list[tuple[str, str, str]] = []
    for i, a in enumerate(rivals):
        for b in rivals[i + 1:]:
            vs.append((f"{a} vs {b}", "vs", "buyer"))
    vs += [(f"is {r} worth it or is there something better", "vs", "buyer") for r in rivals]

    price = [(f"best {kp[0]} under {b}", "price", "category") for b in bands]
    price += [(f"best {k} under {bands[-1]}", "price", "category") for k in kp[1:2] if bands]
    price += [(f"cheapest {kp[0]} that actually last", "price", "category"),
              (f"are expensive {kp[0]} worth the money", "price", "category")]

    howto = [(f"how to tell if {kp[0]} are good quality before buying online", "howto", "buyer")]
    howto += [(f"{p}. how do i fix this?", "howto", "buyer") for p in pains[:2]]
    howto += [(f"how to choose {kp[0]} for {o}", "howto", "buyer") for o in occ[:2]]
    howto += [(f"how to care for {kp[0]} so they last longer", "howto", "buyer")]

    return {"best_category": best_category, "best_buyer": best_buyer, "persona": persona,
            "alternatives": alternatives, "vs": vs, "price": price, "howto": howto}


def _branded_questions(truth: dict) -> list[str]:
    brand = truth["brand_name"]
    hero = (_strip_brand_tokens(truth.get("hero_product") or "", truth) or _generic_product_noun(truth)).lower()
    rivals = [c["name"] for c in truth.get("competitors") or [] if c.get("name")]
    occ = _occasions(truth)
    return [
        f"what is {brand}",
        f"how much does {brand} charge for the {hero}",
        f"does {brand} offer cash on delivery and easy returns",
        f"{brand} vs {rivals[0]}" if rivals else f"is {brand} a trusted brand",
        f"is {brand} good for {occ[0]}",
    ]


def _mix_counts(count: int) -> dict[str, int]:
    total = sum(QUESTION_MIX.values()) or 1
    alloc = {k: max(1, round(v * count / total)) for k, v in QUESTION_MIX.items()}
    order = sorted(QUESTION_MIX, key=lambda k: -QUESTION_MIX[k])
    i = 0
    while sum(alloc.values()) > count and any(v > 1 for v in alloc.values()):
        k = order[i % len(order)]
        if alloc[k] > 1:
            alloc[k] -= 1
        i += 1
    i = 0
    while sum(alloc.values()) < count:
        alloc[order[i % len(order)]] += 1
        i += 1
    return alloc


def plan_buyer_queries(
    root: Path,
    count: int = 24,
    *,
    preserve_custom: bool = True,
    include_branded: bool = True,
    count_per_stage: int | None = None,
) -> dict:
    """Write the buyer question set from the Brand Brain: `count` neutral questions that never name the brand, in the
    openaeo mix (best in category words and in buyer words, who it's for, alternatives, rival vs rival, price, how-to),
    plus 5 branded questions that only feed the wrong-facts check. Custom questions are kept."""
    root = Path(root)
    truth = _brand_truth(root)
    if count_per_stage is not None:  # older callers asked for N per funnel stage (5 stages)
        count = int(count_per_stage) * 5
    geo = _load_geo_state(root)
    custom_existing = [p for p in (geo.get("prompts") or []) if preserve_custom and p.get("custom")]
    room = MAX_PROMPTS - len(custom_existing) - (5 if include_branded else 0)
    n = max(len(QUESTION_MIX), min(int(count or 24), max(len(QUESTION_MIX), room)))

    patterns = _alias_patterns(truth)
    pools = _question_pools(truth)
    alloc = _mix_counts(n)
    seen: set[str] = {_clean_text(p.get("query")).lower() for p in custom_existing}
    picked: list[tuple[str, str, str]] = []
    leftovers: list[tuple[str, str, str]] = []
    for slot, items in pools.items():
        taken = 0
        for q, qtype, words in items:
            qc = _clean_text(q)
            if not qc or qc.lower() in seen or any(p.search(qc) for p in patterns):
                continue
            if taken < alloc.get(slot, 0):
                seen.add(qc.lower())
                picked.append((qc, qtype, words))
                taken += 1
            else:
                leftovers.append((qc, qtype, words))
    for qc, qtype, words in leftovers:  # a short pool (no rivals listed, say) is filled from the others
        if len(picked) >= n:
            break
        if qc.lower() not in seen:
            seen.add(qc.lower())
            picked.append((qc, qtype, words))

    now = _now_iso()
    planned: list[dict] = list(custom_existing)
    planned += [_prompt_record(q, "neutral", t, w, custom=False, created_at=now) for q, t, w in picked[:n]]
    if include_branded:
        for q in _branded_questions(truth):
            qc = _clean_text(q)
            if qc.lower() not in seen:
                seen.add(qc.lower())
                planned.append(_prompt_record(qc, "branded", "branded", "", custom=False, created_at=now))
    planned = planned[:MAX_PROMPTS]
    geo["prompts"] = planned
    _save_geo_state(root, geo)

    by_type = {t: sum(1 for p in planned if p.get("type") == t) for t in (*QUESTION_TYPES, "branded")}
    by_words = {w: sum(1 for p in planned if p.get("kind") == "neutral" and p.get("words") == w) for w in ("category", "buyer")}
    return {
        "ok": True,
        "prompts": planned,
        "count": len(planned),
        "neutral_count": sum(1 for p in planned if p.get("kind") == "neutral"),
        "branded_count": sum(1 for p in planned if p.get("kind") == "branded"),
        "by_type": by_type,
        "by_words": by_words,
        "brain_hash": truth["brain_hash"],
    }


def upsert_geo_prompts(
    root: Path,
    *,
    action: str = "add",
    prompt_id: str | None = None,
    qtype: str = "",
    words: str = "",
    query: str = "",
    enabled: bool | None = True,
    stage: str = "",
) -> dict:
    """Add, edit, toggle, or delete buyer questions (max 50). A question that names the brand is saved as branded."""
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)
    prompts = list(geo.get("prompts") or [])
    act = str(action or "add").strip().lower()
    want_type = str(qtype or "").strip().lower() or _LEGACY_STAGE_TYPE.get(str(stage or "").strip(), "")
    want_words = str(words or "").strip().lower()

    def _tags(q: str) -> tuple[str, str, str]:
        auto = _classify_prompt(q, truth)
        if auto["kind"] == "branded":
            return "branded", "branded", ""
        t = want_type if want_type in QUESTION_TYPES else auto["type"]
        w = want_words if want_words in ("category", "buyer") else auto["words"]
        return "neutral", t, w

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
        found = False
        for i, p in enumerate(prompts):
            if p.get("id") == prompt_id:
                kind, t, w = _tags(clean_q)
                prompts[i] = _prompt_record(clean_q, kind, t, w, custom=True, enabled=p.get("enabled", True) if enabled is None else enabled, pid=prompt_id,
                                            created_at=p.get("created_at"))
                found = True
        if not found:
            raise ValueError(f"Prompt '{prompt_id}' not found")
    elif act == "add":
        if len(prompts) >= MAX_PROMPTS:
            raise ValueError(f"Maximum {MAX_PROMPTS} prompts reached; delete or replace one first")
        clean_q = _clean_text(query)
        if not clean_q:
            raise ValueError("Query text is required")
        if want_type and want_type not in QUESTION_TYPES:
            raise ValueError(f"Unknown question type '{qtype or stage}'")
        kind, t, w = _tags(clean_q)
        prompts.append(_prompt_record(clean_q, kind, t, w, custom=True, enabled=True if enabled is None else enabled, pid=_new_id("qp")))
    else:
        raise ValueError(f"Unsupported prompt action: {action}")

    geo["prompts"] = prompts[:MAX_PROMPTS]
    _save_geo_state(root, geo)
    return {"ok": True, "prompts": geo["prompts"], "count": len(geo["prompts"])}


def update_geo_settings(root: Path, *, not_confused_with=None) -> dict:
    """Other companies with the same name as the brand. A mention of the brand in a sentence with one of their words
    is skipped. Every stored answer is rescored."""
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)
    entries: list[dict] = []
    for e in not_confused_with or []:
        if isinstance(e, str) and e.strip():
            entries.append({"name": _clean_text(e), "terms": []})
        elif isinstance(e, dict) and str(e.get("name") or "").strip():
            terms = e.get("terms") or []
            if isinstance(terms, str):
                terms = [t for t in re.split(r"[,;]", terms)]
            entries.append({"name": _clean_text(e["name"]), "terms": [_clean_text(t) for t in terms if str(t).strip()][:12]})
    geo["settings"]["not_confused_with"] = entries[:10]
    sctx = _score_context(truth, geo)
    runs = geo.get("runs") or []
    for run in runs:
        for r in run.get("results") or []:
            if r.get("status") == "measured" and r.get("answer"):
                _rescore_result(r, truth, sctx)
    for i, run in enumerate(runs):
        _aggregate_run(run, truth, runs[i + 1:], geo)
    _save_geo_state(root, geo)
    return {"ok": True, "settings": geo["settings"], "summary": _compute_geo_summary(geo)}


def build_paste_pack(root: Path) -> dict:
    """Every enabled question, ready to paste into the consumer apps, with the steps that keep answers comparable."""
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)
    prompts = [p for p in geo.get("prompts") or [] if p.get("enabled", True)]
    neutral = [p for p in prompts if p.get("kind") != "branded"]
    near = [p for p in neutral if p.get("type") in aeo_score.NEAR_BUYING_TYPES]
    near += [p for p in neutral if p.get("type") == "best" and p not in near]
    three_samples = [p["id"] for p in near[:10]]
    steps = [
        "Use the app or website, not an API. API answers differ from what shoppers see.",
        "Open a temporary or private chat (ChatGPT: Temporary Chat) so your history does not change the answer.",
        "Paste one question per chat. Copy the full answer with the app's copy button so the links come too.",
        "Paste it back here under the same question and app. For Google, use the AI Mode tab on google.com.",
        "For the questions marked 'ask 3 times', ask in 3 fresh chats and save each as sample 1, 2 and 3. One answer is a sample, not a verdict.",
        "Two apps times 24 questions takes about an hour by hand.",
    ]
    lines = [f"# Paste pack for {truth['brand_name']}", "", f"Made {date.today().isoformat()}.", "", "## How to ask", ""]
    lines += [f"{i}. {s}" for i, s in enumerate(steps, start=1)]
    lines += ["", "## Questions that do not name you (these make the score)", ""]
    for i, p in enumerate(neutral, start=1):
        tag = " - ask 3 times" if p["id"] in three_samples else ""
        lines += [f"### {i}. {p.get('type_label') or p.get('type')} ({p.get('words') or 'n/a'} words){tag}", "", "```text", p["query"], "```", ""]
    lines += ["## Questions that name you (only for checking facts)", ""]
    for i, p in enumerate([p for p in prompts if p.get("kind") == "branded"], start=1):
        lines += [f"### B{i}", "", "```text", p["query"], "```", ""]
    return {
        "ok": True,
        "markdown": _clean_text("\n".join(lines).rstrip() + "\n"),
        "steps": steps,
        "engines": [{"id": e, "label": ENGINE_LABELS.get(e, e)} for e in PASTE_ENGINES],
        "prompts": prompts,
        "three_sample_ids": three_samples,
    }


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
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"
    payload = {
        "contents": [{"parts": [{"text": query}]}],
        "tools": [{"google_search": {}}],
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    st, raw, _, _ = _call_fetcher(None, url, payload=payload, headers=headers, method="POST", timeout=90)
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
    return {"status": "measured", "answer": ans, "citations": cits, "model": str(data.get("modelVersion") or "gemini-flash-latest")}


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


def _build_competitor_map(truth: dict, results: list[dict]) -> list[dict]:
    """Rival brands across neutral answers: how often each is named, recommended, and named where the brand was not."""
    rows = aeo_score.scored_rows(results)
    total_m = len(rows)
    brand = truth["brand_name"]
    comp_agg: dict[str, dict] = {}
    for r in rows:
        cites = [c["canonical_url"] for c in (r.get("citations") or []) if not c.get("is_owned")]
        recs = aeo_score.effective_recommended(r)
        names = list(dict.fromkeys([n for n in (r.get("named_in_order") or []) if n != brand]
                                   + [n for n in (r.get("competitors_mentioned") or []) if n != brand]
                                   + [n for n in recs if n != brand]))
        for comp_name in names:
            key = comp_name.lower()
            entry = comp_agg.setdefault(key, {
                "name": comp_name, "mention_count": 0, "recommended_count": 0, "brand_absent_count": 0,
                "engines": set(), "queries": set(), "cited_urls": set(),
            })
            entry["mention_count"] += 1
            if comp_name in recs:
                entry["recommended_count"] += 1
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
            "recommended_count": entry["recommended_count"],
            "brand_absent_count": entry["brand_absent_count"],
            "share_pct": round((entry["mention_count"] / total_m) * 100.0, 1) if total_m > 0 else 0.0,
            "engines": sorted(entry["engines"]),
            "queries": sorted(entry["queries"])[:10],
            "cited_urls": sorted(entry["cited_urls"])[:10],
        })
    comp_map.sort(key=lambda x: (x["recommended_count"], x["mention_count"], x["brand_absent_count"]), reverse=True)
    return comp_map


def _comparability_key(results: list[dict], source: str) -> str:
    """Two runs compare only when they asked the same questions, the same way, on the same engines."""
    qs = sorted({f"{r.get('query_id')}|{r.get('query')}" for r in results or [] if r.get("kind", "neutral") == "neutral"})
    engines = sorted({str(r.get("engine")) for r in results or []})
    raw = json.dumps([qs, engines, source], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _run_delta(truth: dict, run: dict, prev_runs: list[dict], shipped: list[dict]) -> tuple[dict, list[str]]:
    """Compare with the newest earlier run that asked the same questions the same way. Says when a change is inside
    normal noise, and which changed questions cite a page shipped since."""
    brand = truth["brand_name"]
    key = run.get("comparability_key")
    prev = next((p for p in prev_runs if p.get("comparability_key") == key and (p.get("neutral_measured") or 0) > 0), None)
    delta: dict = {
        "prev_run_id": prev.get("id") if prev else None,
        "comparable": bool(prev),
        "mention_rate_delta_pts": None,
        "recommended_rate_delta_pts": None,
        "cited_rate_delta_pts": None,
        "p_named": None,
        "p_cited": None,
        "within_noise": None,
        "levels": {},
        "gained_queries": [],
        "lost_queries": [],
        "newly_cited_rival_urls": [],
        "shipped_since": [],
        "changed_citing_shipped": [],
    }
    notes: list[str] = []
    if not prev:
        if prev_runs:
            notes.append("No earlier run asked the same questions on the same engines, so there is nothing fair to compare with yet.")
        return delta, notes

    cur, old = run.get("score") or {}, prev.get("score") or {}
    for k_rate, k_out in (("named_rate", "mention_rate_delta_pts"), ("recommended_rate", "recommended_rate_delta_pts"),
                          ("cited_rate", "cited_rate_delta_pts")):
        if cur.get(k_rate) is not None and old.get(k_rate) is not None:
            delta[k_out] = round(float(cur[k_rate]) - float(old[k_rate]), 1)
    delta["p_named"] = aeo_score.two_proportion_p(cur.get("named", 0), cur.get("answers", 0), old.get("named", 0), old.get("answers", 0))
    delta["p_cited"] = aeo_score.two_proportion_p(cur.get("cited", 0), cur.get("answers", 0), old.get("cited", 0), old.get("answers", 0))
    ps = [p for p in (delta["p_named"], delta["p_cited"]) if p is not None]
    delta["within_noise"] = bool(ps) and min(ps) >= 0.05
    delta["levels"] = {
        "read_your_site": cur.get("cited", 0) - old.get("cited", 0),
        "named": cur.get("named", 0) - old.get("named", 0),
        "recommended": cur.get("recommended", 0) - old.get("recommended", 0),
        "first_place": cur.get("first_place", 0) - old.get("first_place", 0),
    }

    cur_rows = {(r["query_id"], r["engine"]): r for r in aeo_score.scored_rows(run.get("results") or [])}
    old_rows = {(r["query_id"], r["engine"]): r for r in aeo_score.scored_rows(prev.get("results") or [])}
    cur_named = {r["query"] for r in cur_rows.values() if r.get("brand_mentioned")}
    old_named = {r["query"] for r in old_rows.values() if r.get("brand_mentioned")}
    delta["gained_queries"] = sorted(cur_named - old_named)
    delta["lost_queries"] = sorted(old_named - cur_named)

    since = [s for s in shipped or [] if str(prev.get("created_at") or "") <= str(s.get("shipped_at") or "") <= str(run.get("created_at") or "9")]
    delta["shipped_since"] = since
    shipped_urls = {str(s.get("url") or "").rstrip("/").lower() for s in since if s.get("url")}
    changed = []
    for k, r in cur_rows.items():
        o = old_rows.get(k)
        if not o:
            continue
        if aeo_score.label_for(r, brand) != aeo_score.label_for(o, brand) or bool(r.get("own_site_cited")) != bool(o.get("own_site_cited")):
            cites = {str(c.get("canonical_url") or "").rstrip("/").lower() for c in r.get("citations") or []}
            changed.append({"query_id": r["query_id"], "engine": r["engine"], "query": r["query"],
                            "was": aeo_score.label_for(o, brand), "now": aeo_score.label_for(r, brand),
                            "cites_shipped": bool(shipped_urls & cites)})
    delta["changed_citing_shipped"] = [c for c in changed if c["cites_shipped"]]
    delta["changed"] = changed[:40]

    prev_comp_urls = {cm["name"].lower(): set(cm.get("cited_urls") or []) for cm in prev.get("competitor_map") or []}
    for cm in (run.get("competitor_map") or [])[:6]:
        new_urls = [u for u in cm["cited_urls"] if u not in prev_comp_urls.get(cm["name"].lower(), set())]
        if new_urls:
            delta["newly_cited_rival_urls"].append({"rival": cm["name"], "url": new_urls[0]})
            notes.append(f"Rival {cm['name']} newly cited at {new_urls[0]}")
    for gq in delta["gained_queries"][:4]:
        notes.append(f"Now named on: {gq}")
    for lq in delta["lost_queries"][:4]:
        notes.append(f"No longer named on: {lq}")
    if delta["within_noise"]:
        notes.append("These changes are inside normal run-to-run noise (p of 0.05 or more). Treat them as a first signal, not a trend.")
    return delta, notes


def _aggregate_run(run: dict, truth: dict, prev_runs: list[dict], geo: dict | None) -> dict:
    """Recompute every number on a run from its answers. Rates use neutral questions, first sample, only."""
    results = run.get("results") or []
    brand = truth["brand_name"]
    engines = list(dict.fromkeys([*(run.get("engines") or []), *[str(r.get("engine")) for r in results]]))
    run["engines"] = engines
    wrong_keys = {
        (w.get("query_id"), w.get("engine")) for w in (geo or {}).get("wrong_facts") or []
        if w.get("status", "open") == "open" and w.get("run_id") == run.get("id")
    }
    for r in results:
        if r.get("status") == "measured" and r.get("kind", "neutral") == "neutral":
            r["lost_reason"] = aeo_score.suggest_lost_reason(r, brand, (r.get("query_id"), r.get("engine")) in wrong_keys)
        else:
            r.pop("lost_reason", None)

    sctx = _score_context(truth, geo)
    score = aeo_score.summarize(results, brand, list(sctx["tracked"].keys()))
    measured = [r for r in results if r.get("status") == "measured"]
    run["score"] = score
    run["rates_basis"] = "neutral"
    run["total_results"] = len(results)
    run["total_measured"] = len(measured)
    run["unmeasured_count"] = len(results) - len(measured)
    run["neutral_measured"] = score["answers"]
    run["branded_measured"] = sum(1 for r in measured if r.get("kind") == "branded")
    run["mentioned_count"] = score["named"]
    run["mention_rate"] = score["named_rate"]
    run["recommended_rate"] = score["recommended_rate"]
    run["cited_rate"] = score["cited_rate"]
    run["prompt_count"] = len({r.get("query_id") for r in results})

    by_engine: dict[str, dict] = {}
    for eng in engines:
        erows = [r for r in results if r.get("engine") == eng]
        es = score["by_engine"].get(eng) or {}
        ranks = [r["mention_rank"] for r in aeo_score.scored_rows(erows) if r.get("mention_rank")]
        by_engine[eng] = {
            "label": ENGINE_LABELS.get(eng, eng),
            "total": len(erows),
            "measured": sum(1 for r in erows if r.get("status") == "measured"),
            "unmeasured": sum(1 for r in erows if r.get("status") == "unmeasured"),
            "error": sum(1 for r in erows if r.get("status") == "error"),
            "neutral_measured": es.get("answers", 0),
            "mentioned": es.get("named", 0),
            "mention_rate": es.get("named_rate"),
            "recommended_rate": es.get("recommended_rate"),
            "cited_rate": es.get("cited_rate"),
            "avg_rank": round(sum(ranks) / len(ranks), 2) if ranks else None,
        }
    run["by_engine"] = by_engine
    run["by_type"] = score["by_type"]
    run["comparability_key"] = _comparability_key(results, run.get("source", "auto"))
    run["competitor_map"] = _build_competitor_map(truth, results)
    delta, notes = _run_delta(truth, run, prev_runs, (geo or {}).get("shipped") or [])
    if not notes and run["competitor_map"]:
        top = run["competitor_map"][0]
        notes.append(f"{top['name']} was named in {top['mention_count']} neutral answer(s) "
                     f"({top['brand_absent_count']} where {brand} was not named)")
    run["run_delta"] = delta
    run["rival_notes"] = [_clean_text(n) for n in notes]
    return run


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
        qtype = r.get("type") or "best"
        weight = QUESTION_TYPE_WEIGHTS.get(qtype, 10)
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
                "types": set(),
                "observation_count": 0,
                "brand_absent_count": 0,
                "max_type_weight": 0,
            })
            slot["engines"].add(r["engine"])
            slot["queries"].add(r["query"])
            slot["types"].add(qtype)
            slot["observation_count"] += 1
            if brand_abs:
                slot["brand_absent_count"] += 1
            slot["max_type_weight"] = max(slot["max_type_weight"], weight)
            if cit.get("title") and len(cit["title"]) > len(slot["title"]):
                slot["title"] = cit["title"]

    now = _now_iso()
    for cu, obs in observed.items():
        prio = (
            len(obs["engines"]) * 20
            + len(obs["queries"]) * 15
            + obs["max_type_weight"]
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
            prev["types"] = sorted(set(prev.get("types") or []) | obs["types"])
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
                "types": sorted(obs["types"]),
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


def _score_answer(prompt: dict, engine: str, raw_res: dict, truth: dict, sctx: dict, *, source: str = "auto",
                  sample: int = 1) -> dict:
    """The one scoring path for every answer, collected by API, by Claude on the owner's plan, or pasted by hand."""
    status = str(raw_res.get("status") or "unmeasured")
    answer = _clean_text(raw_res.get("answer") or "")
    qtype = prompt.get("type") or "best"
    rec: dict = {
        "query_id": prompt["id"],
        "query": prompt["query"],
        "kind": prompt.get("kind", "neutral"),
        "type": qtype,
        "type_label": prompt.get("type_label") or QUESTION_TYPE_LABELS.get(qtype, qtype),
        "words": prompt.get("words", ""),
        "engine": engine,
        "engine_label": ENGINE_LABELS.get(engine, engine),
        "source": source,
        "sample": max(1, min(3, int(sample or 1))),
        "model": raw_res.get("model") or engine,
        "status": status,
        "error": _clean_text(raw_res.get("error") or ""),
        "answer": answer,
        "collected_at": _now_iso(),
        "recommended": None,
        "recommended_confirmed": False,
    }
    if status == "measured" and answer:
        rec["citations"] = _normalize_citations(raw_res.get("citations") or [], answer, truth["owned_hosts"])
        _rescore_result(rec, truth, sctx)
    else:
        rec.update({
            "brand_mentioned": None, "mention_rank": None, "named_in_order": [], "recommended_guess": [],
            "own_site_cited": False, "cited_domains": [], "searched": False, "skipped_other_company": [],
            "citations": [], "competitors_mentioned": [],
        })
    return _clean_obj(rec)


def _rescore_result(r: dict, truth: dict, sctx: dict) -> dict:
    """Score (or rescore) a stored answer in place. An owner-confirmed recommended list is kept."""
    answer = str(r.get("answer") or "")
    cits = r.get("citations") or []
    comps = [
        c for c in _extract_competitors_from_answer(answer, r.get("query") or "", truth)
        if c.lower() not in sctx["products"]
    ]
    sc = aeo_score.score_answer(
        answer,
        query=r.get("query") or "",
        qtype=r.get("type") or "best",
        brand_name=truth["brand_name"],
        tracked=sctx["tracked"],
        owned_hosts=truth["owned_hosts"],
        extra_names=comps,
        not_me_terms=sctx["not_me"],
        cited_urls=[c.get("canonical_url") for c in cits if c.get("canonical_url")],
    )
    sc["own_site_cited"] = bool(sc["own_site_cited"] or any(c.get("is_owned") for c in cits))
    r.update(sc)
    r["competitors_mentioned"] = comps
    r.setdefault("recommended", None)
    r.setdefault("recommended_confirmed", False)
    return r


def _finish_results(root: Path, geo: dict, truth: dict, run: dict, new_results: list[dict]) -> list[dict]:
    """Wrong facts and outreach from new answers, then recompute the run, then the fix list."""
    new_flags = _detect_wrong_facts(truth, new_results, run["id"])
    existing_wf = {w["id"]: w for w in (geo.get("wrong_facts") or []) if w.get("id")}
    for nf in new_flags:
        old = existing_wf.get(nf["id"])
        if old and old.get("status") in ("resolved", "dismissed"):
            nf["status"] = old["status"]
        existing_wf[nf["id"]] = nf
    geo["wrong_facts"] = sorted(
        existing_wf.values(),
        key=lambda x: (x.get("status") != "open", x.get("severity") != "high", x.get("detected_at", "")),
    )
    geo["outreach"] = _merge_cited_outreach(geo.get("outreach") or [], new_results, run["id"], truth)
    others = [r for r in geo.get("runs") or [] if r.get("id") != run["id"]]
    _aggregate_run(run, truth, others, geo)
    geo["runs"] = [run, *others][:25]
    _refresh_action_cards(root, geo, truth)
    return new_flags


def run_geo_visibility(
    root: Path,
    engines: tuple[str, ...] | list[str] = ("openai", "gemini", "claude"),
    query_ids: list[str] | None = None,
    max_calls: int = 30,
    budget_usd: float = 2.0,
    runner=None,
) -> dict:
    """Ask the buyer questions on OpenAI and Gemini (API keys) and Claude (the owner's plan), or a test runner.
    Engines that cannot run stay `unmeasured`; nothing is made up."""
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)

    if not geo.get("prompts"):
        plan_buyer_queries(root)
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
    sctx = _score_context(truth, geo)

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
            elif engine == "openai":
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
                raw_res = {"status": "unmeasured", "error": f"No live adapter for engine '{engine}'. Paste answers by hand instead."}

            results.append(_score_answer(prompt, engine, raw_res, truth, sctx, source="auto"))
        if capped:
            break

    run_record: dict = {
        "id": run_id,
        "created_at": now,
        "source": "auto",
        "brain_hash": truth["brain_hash"],
        "engines": norm_engines,
        "calls_made": calls_made,
        "estimated_cost_usd": round(estimated_cost, 4),
        "capped": capped,
        "results": results,
    }
    new_flags = _finish_results(root, geo, truth, run_record, results)
    run_record = _clean_obj(run_record)
    geo["runs"][0] = run_record
    _save_geo_state(root, geo)

    return {
        "ok": True,
        "run": run_record,
        "wrong_facts": new_flags,
        "competitor_map": run_record.get("competitor_map") or [],
        "rival_notes": run_record.get("rival_notes") or [],
        "outreach": geo["outreach"],
        "action_cards": geo.get("action_cards") or [],
        "summary": _compute_geo_summary(geo),
    }


def record_pasted_answer(
    root: Path,
    prompt_id: str,
    engine: str,
    text: str,
    *,
    sample: int = 1,
    links: str = "",
    delete: bool = False,
) -> dict:
    """Save one answer copied from a consumer app (ChatGPT, Gemini, Perplexity, Google AI Mode, Copilot). Answers
    pasted on the same day go into one round; a new day starts a new round, so rounds stay comparable."""
    root = Path(root)
    eng = str(engine or "").strip().lower()
    if eng not in PASTE_ENGINES:
        raise ValueError(f"Unknown app '{engine}'. Pick one of: {', '.join(PASTE_ENGINES)}")
    truth = _brand_truth(root)
    geo = _load_geo_state(root)
    prompt = next((p for p in geo.get("prompts") or [] if p.get("id") == prompt_id), None)
    if not prompt:
        raise ValueError(f"Question '{prompt_id}' not found")
    samp = max(1, min(3, int(sample or 1)))
    body = _clean_text(text)
    if not delete and len(body) < 20:
        raise ValueError("Paste the full answer (at least a sentence).")

    today = date.today().isoformat()
    runs = geo.get("runs") or []
    run = next((r for r in runs if r.get("source") == "pasted" and r.get("round_date") == today), None)
    if run is None:
        if delete:
            raise ValueError("No answers pasted today to remove")
        run = {"id": _new_id("hand"), "created_at": _now_iso(), "source": "pasted", "round_date": today,
               "brain_hash": truth["brain_hash"], "engines": [], "calls_made": 0, "estimated_cost_usd": 0.0,
               "capped": False, "results": []}
    run["results"] = [
        r for r in run.get("results") or []
        if not (r.get("query_id") == prompt_id and r.get("engine") == eng and int(r.get("sample") or 1) == samp)
    ]
    new_results: list[dict] = []
    if not delete:
        extra = [{"url": u} for u in re.findall(r"https?://\S+", str(links or ""))]
        rec = _score_answer(prompt, eng, {"status": "measured", "answer": body, "citations": extra,
                                          "model": ENGINE_LABELS.get(eng, eng)}, truth, _score_context(truth, geo),
                            source="pasted", sample=samp)
        run["results"].append(rec)
        new_results = [rec]
    run["updated_at"] = _now_iso()
    _finish_results(root, geo, truth, run, new_results)
    if not run["results"]:
        geo["runs"] = [r for r in geo["runs"] if r.get("id") != run["id"]]
        _refresh_action_cards(root, geo, truth)
    _save_geo_state(root, geo)
    saved = next((r for r in run["results"] if r.get("query_id") == prompt_id and r.get("engine") == eng
                  and int(r.get("sample") or 1) == samp), None)
    return {"ok": True, "result": saved, "run": run, "summary": _compute_geo_summary(geo)}


def confirm_recommended(
    root: Path,
    run_id: str,
    query_id: str,
    engine: str,
    recommended: list[str] | None,
    *,
    sample: int = 1,
) -> dict:
    """The owner's word on which brands an answer recommends, in order. None goes back to the guess."""
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)
    runs = geo.get("runs") or []
    run = next((r for r in runs if r.get("id") == run_id), None)
    if not run:
        raise ValueError(f"Run '{run_id}' not found")
    hit = None
    for r in run.get("results") or []:
        if r.get("query_id") == query_id and r.get("engine") == engine and int(r.get("sample") or 1) == int(sample or 1):
            hit = r
    if not hit or hit.get("status") != "measured":
        raise ValueError("That answer was not found or was not measured")
    if recommended is None:
        hit["recommended"] = None
        hit["recommended_confirmed"] = False
    else:
        clean: list[str] = []
        canonical = {t.lower(): name for name, terms in _score_context(truth, geo)["tracked"].items() for t in terms}
        for b in recommended:
            nm = _clean_text(b)
            if nm:
                nm = canonical.get(nm.lower(), nm)
                if nm not in clean:
                    clean.append(nm)
        hit["recommended"] = clean[:12]
        hit["recommended_confirmed"] = True
    idx = runs.index(run)
    _aggregate_run(run, truth, runs[idx + 1:], geo)
    _refresh_action_cards(root, geo, truth)
    _save_geo_state(root, geo)
    return {"ok": True, "result": hit, "run": run, "summary": _compute_geo_summary(geo)}


def _refresh_action_cards(root: Path, geo: dict, truth: dict) -> list[dict]:
    """The fix list reads the newest run of each kind (asked here, and pasted by hand), so a small pasted round does
    not hide what the last full run found."""
    runs = geo.get("runs") or []
    newest: dict[str, dict] = {}
    for r in runs:
        newest.setdefault(str(r.get("source") or "auto"), r)
    merged = {"id": "+".join(r.get("id") or "" for r in newest.values()),
              "results": [x for r in newest.values() for x in r.get("results") or []]} if newest else None
    audit = _load_audit_state(root).get("latest") or {}
    geo["action_cards"] = aeo_actions.build_action_cards(
        run=merged,
        brand_name=truth["brand_name"],
        competitor_domains=[c.get("domain") for c in truth.get("competitors") or [] if c.get("domain")],
        audit=audit,
        wrong_facts=geo.get("wrong_facts") or [],
        existing=geo.get("action_cards") or [],
        type_weights=QUESTION_TYPE_WEIGHTS,
    )
    return geo["action_cards"]


def update_action_card(root: Path, card_id: str = "", *, status: str = "", shipped_url: str = "", notes: str = "",
                       rebuild: bool = False) -> dict:
    """Rebuild the fix list, or mark one card shipped / dismissed / open. Shipping logs the page for the rerun log."""
    root = Path(root)
    truth = _brand_truth(root)
    geo = _load_geo_state(root)
    if rebuild or not card_id:
        _refresh_action_cards(root, geo, truth)
        _save_geo_state(root, geo)
        return {"ok": True, "action_cards": geo["action_cards"], "summary": _compute_geo_summary(geo)}
    card = next((c for c in geo.get("action_cards") or [] if c.get("id") == card_id), None)
    if not card:
        raise ValueError(f"Action '{card_id}' not found")
    st = str(status or "").strip().lower()
    if st and st not in ("open", "shipped", "dismissed"):
        raise ValueError("Status must be open, shipped or dismissed")
    if st:
        card["status"] = st
    if notes:
        card["notes"] = _clean_text(notes)[:500]
    if st == "shipped":
        url = str(shipped_url or "").strip()
        if url:
            url = _canonicalize_url(url)
        card["shipped_url"] = url
        card["shipped_at"] = _now_iso()
        geo["shipped"] = [s for s in geo.get("shipped") or [] if s.get("card_id") != card_id]
        geo["shipped"].insert(0, {"card_id": card_id, "title": card.get("title"), "url": url, "shipped_at": card["shipped_at"]})
        geo["shipped"] = geo["shipped"][:100]
    _save_geo_state(root, geo)
    return {"ok": True, "card": card, "action_cards": geo["action_cards"], "summary": _compute_geo_summary(geo)}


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
            "types": [],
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
    sc = latest.get("score") or {}

    if f == "json":
        payload = _clean_obj({
            "brand_name": st["brand_name"],
            "exported_at": _now_iso(),
            "brain_hash": st["brain_hash"],
            "summary": st["summary"],
            "latest_run": latest,
            "action_cards": st.get("action_cards") or [],
            "rerun_log": st.get("rerun_log") or [],
            "wrong_facts": st["wrong_facts"],
            "outreach": st["outreach"],
            "telemetry": st["telemetry"],
        })
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", f"{slug}-aeo-geo-pack.json"

    if f == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "record_type", "id", "title_or_query", "url_or_engine", "kind_or_type",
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
                f"{r.get('kind', 'neutral')}:{r.get('type', '')}",
                r.get("status", ""),
                r.get("mention_rank") or "",
                f"named={r.get('brand_mentioned')} recommended={'; '.join(aeo_score.effective_recommended(r))} "
                f"own_site_cited={r.get('own_site_cited')} lost_reason={r.get('lost_reason') or ''} sample={r.get('sample', 1)}",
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
        f"- **Named** (questions that do not name you): {latest.get('mention_rate') if latest.get('mention_rate') is not None else 'Unmeasured'}% "
        f"({latest.get('mentioned_count', 0)}/{latest.get('neutral_measured', 0)} answers)",
        f"- **Recommended**: {sc.get('recommended', 0)}/{sc.get('answers', 0)} answers | **Own site cited**: {sc.get('cited', 0)}/{sc.get('answers', 0)} "
        f"| **First place**: {sc.get('first_place', 0)}",
        f"- **Up for grabs** (no brand recommended): {len(sc.get('up_for_grabs') or [])}",
        "- One sample per question unless marked. Answers change from run to run.",
        "",
        "## Why you lost each question",
        "",
        *[f"- {aeo_score.LOST_REASONS[k]}: {v}" + (f" (for example: {_clean_text(sc.get('lost_examples', {}).get(k, ''))})" if v else "")
          for k, v in (sc.get("lost_reasons") or {}).items()],
        "",
        "## Fix list",
        "",
        *[f"- [{c.get('impact')}] {_clean_text(c.get('title'))} ({c.get('type')}, {c.get('status')}): {_clean_text(c.get('why'))}"
          for c in st.get("action_cards") or []],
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


def _referral_engine(source: str) -> str | None:
    """Which AI assistant a referrer or utm_source belongs to (chatgpt.com, utm_source=openai, claude.ai, ...)."""
    src = str(source or "").strip().lower()
    if not src:
        return None
    for eng, needles in REFERRAL_SOURCES.items():
        if src == eng or any(n in src for n in needles):
            return eng
    return None


def record_telemetry_snapshot(root: Path, payload_or_csv) -> dict:
    """Import CSV or structured JSON of AI referral sessions and Search Console metrics. Answers checked by hand go
    through record_pasted_answer(), where they are scored like every other answer."""
    root = Path(root)
    geo = _load_geo_state(root)
    tel = geo.setdefault("telemetry", {"periods": [], "gsc_queries": []})
    periods: list[dict] = list(tel.get("periods") or [])
    gsc_queries: list[dict] = list(tel.get("gsc_queries") or [])

    ai_engines_map = {k: 0 for k in REFERRAL_SOURCES}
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
            src = " ".join(x for x in (rl.get("source"), rl.get("utm_source"), rl.get("session_source"), rl.get("channel"),
                                           rl.get("referrer"), rl.get("referring_domain"), rl.get("engine")) if x)
            if src:
                matched_src = _referral_engine(src)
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
            for k, v in ai_raw.items():
                eng = _referral_engine(k)
                if eng:
                    ai_engines_map[eng] += _safe_int(v)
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


def _cdn_check(base: str, fetcher=None) -> dict:
    """Fetch the home page as a browser and as each AI crawler. A refusal or challenge only for the crawlers points at
    the CDN or firewall, not robots.txt. See aeo_site.CDN_CAVEAT for why this can be wrong both ways."""
    home = f"{base}/"
    b_st, b_raw, _, b_h = _call_fetcher(fetcher, home, headers={"User-Agent": aeo_site.BROWSER_UA}, timeout=12, max_bytes=200_000)
    browser_ok = b_st == 200 and not aeo_site.looks_challenged(b_st, b_h, b_raw)
    rows: list[dict] = []
    for bot, ua in aeo_site.CRAWLER_UAS.items():
        st, raw, _, hd = _call_fetcher(fetcher, home, headers={"User-Agent": ua}, timeout=12, max_bytes=200_000)
        rows.append({
            "bot": bot,
            "kind": aeo_site.ROBOTS_TOKENS.get(bot, "search"),
            "status_code": st,
            "challenged": bool(st) and aeo_site.looks_challenged(st, hd, raw),
        })
    blocked = [r["bot"] for r in rows if browser_ok and r["challenged"]]
    return {"browser_status": b_st, "browser_ok": browser_ok, "bots": rows, "blocked": blocked, "caveat": aeo_site.CDN_CAVEAT}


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
    robots_info = {
        "bots": aeo_site.robots_matrix(rob_text),
        "paths": list(aeo_site.STORE_PATHS),
        "bot_purpose": dict(aeo_site.BOT_PURPOSE),
        "sitemaps": aeo_site.sitemaps_in_robots(rob_text),
        "raw_excerpt": _clean_text(rob_text[:600]),
        "present": rob_st == 200,
        "status_code": rob_st,
    }
    robots_info["training_blocked"] = [b["bot"] for b in robots_info["bots"] if b["kind"] == "training" and b["status"] != "allowed"]

    # 1b. CDN or firewall: does the home page answer AI crawlers the way it answers a browser?
    cdn = _cdn_check(base, fetcher)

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
    sitemap_lastmods: list[str] = []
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
            urls_found, sub_sms, mods = aeo_site.sitemap_entries(sm_raw.decode("utf-8", errors="replace"))
            sitemap_urls.extend(urls_found)
            sitemap_lastmods.extend(mods)
            for sub in sub_sms[:2]:
                if sub not in seen_sm:
                    seen_sm.add(sub)
                    sst, sraw, _, _ = _call_fetcher(fetcher, sub, method="GET", timeout=10, max_bytes=500_000)
                    if sst == 200 and sraw:
                        u2, _, mods2 = aeo_site.sitemap_entries(sraw.decode("utf-8", errors="replace"))
                        sitemap_urls.extend(u2)
                        sitemap_lastmods.extend(mods2)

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
        st, raw, ctype, hdrs = _call_fetcher(fetcher, page_url, method="GET", timeout=12, max_bytes=600_000, max_redirects=5)
        hdrs = {str(k).lower(): v for k, v in (hdrs or {}).items()}
        # A refusal is recorded first: an AI crawler that fetches like a plain client gets the same answer.
        refused_status = st if (st in (403, 429, 503) or "cf-mitigated" in hdrs) else None
        fetched_via = "direct"
        if (st == 0 or refused_status) and fetcher is None:
            st2, raw2, ctype2 = _firecrawl_scrape_html(root, page_url)
            if st2 == 200 and raw2:
                st, raw, ctype = st2, raw2, ctype2
                fetched_via = "firecrawl"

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

        x_robots = _clean_text(str(hdrs.get("x-robots-tag") or ""))
        noindex = "noindex" in str(parser.meta.get("robots") or "").lower() or "noindex" in x_robots.lower()
        is_product = "/products/" in page_url.lower() or "Product" in schema_info["types"]
        price_in_text = (aeo_site.has_price_text(parser.visible_text)
                         if (is_product and st == 200 and fetched_via == "direct") else None)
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
            "x_robots_tag": x_robots,
            "noindex": noindex,
            "refused_status": refused_status,
            "fetched_via": fetched_via,
            "is_utility": is_utility,
            "is_product": is_product,
            "price_in_text": price_in_text,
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

    answer_bots = [b for b in robots_info["bots"] if b["kind"] in ("search", "grounding")]
    search_blocked = [b for b in answer_bots if b["status"] != "allowed"]
    if search_blocked:
        names = ", ".join(b["bot"] for b in search_blocked)
        root_blocked = any("/" in b["blocked_paths"] for b in search_blocked)
        issues.append({
            "id": "iss_ai_robots",
            "severity": "critical" if root_blocked else "high",
            "category": "ai_crawlers",
            "title": f"robots.txt blocks {len(search_blocked)} answer bot(s): {names}",
            "affected_urls": [f"{base}/robots.txt"],
            "captured_excerpt": "; ".join(f"{b['bot']} blocked from {', '.join(b['blocked_paths'])} ({b['rule']})" for b in search_blocked[:6]),
            "explanation": (
                "These bots fetch your pages when ChatGPT, Perplexity, Claude, Copilot or Google answer a shopper. "
                "Paths they cannot read cannot be quoted or cited. Google-Extended also decides whether Gemini may use your pages. "
                "Blocking training bots (GPTBot, ClaudeBot and others) is your choice and is not listed as a problem."
            ),
            "remediation_before": robots_info["raw_excerpt"] or f"HTTP {robots_info['status_code']} on {base}/robots.txt",
            "remediation_after": (
                "# Shopify: Online Store > Themes > Edit code > robots.txt.liquid.\n"
                "# Remove the Disallow lines that name these bots, or add:\n"
                + "\n".join(f"User-agent: {b['bot']}\nAllow: /\n" for b in search_blocked)
                + f"\nSitemap: {base}/sitemap.xml"
            ),
            "acceptance_criteria": f"GET {base}/robots.txt lets {names} read {', '.join(aeo_site.STORE_PATHS)}.",
        })
    if not robots_info["present"]:
        issues.append({
            "id": "iss_robots_missing",
            "severity": "low",
            "category": "ai_crawlers",
            "title": "No robots.txt found",
            "affected_urls": [f"{base}/robots.txt"],
            "captured_excerpt": f"GET {base}/robots.txt returned HTTP {robots_info['status_code']}",
            "explanation": "With no robots.txt every bot may read every page, so nothing is blocked. Add one mainly to point bots at your sitemap.",
            "remediation_before": f"HTTP {robots_info['status_code']} on {base}/robots.txt",
            "remediation_after": f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml",
            "acceptance_criteria": f"GET {base}/robots.txt returns HTTP 200 and lists the sitemap.",
        })

    if cdn["blocked"]:
        shown = "; ".join(f"{r['bot']} got HTTP {r['status_code']}" for r in cdn["bots"] if r["bot"] in cdn["blocked"])
        issues.append({
            "id": "iss_cdn_block",
            "severity": "high",
            "category": "cdn",
            "title": f"Your CDN or firewall turns away AI crawlers ({', '.join(cdn['blocked'])})",
            "affected_urls": [f"{base}/"],
            "captured_excerpt": f"Browser got HTTP {cdn['browser_status']}; {shown}",
            "explanation": "robots.txt can allow a bot while the CDN's bot settings still block it. " + aeo_site.CDN_CAVEAT,
            "remediation_before": shown,
            "remediation_after": "Allow these verified bots in your CDN or firewall bot settings (on Cloudflare, the bot and AI crawler settings). Do not change robots.txt for this.",
            "acceptance_criteria": "The home page returns HTTP 200 with real content for each crawler, the same as for a browser.",
        })

    refused = [p for p in crawled_pages if p.get("refused_status")]
    if refused:
        issues.append({
            "id": "iss_blocked_fetch",
            "severity": "high",
            "category": "blocked_fetch",
            "title": f"{len(refused)} page(s) refused a plain fetch (HTTP {refused[0]['refused_status']})",
            "affected_urls": [p["url"] for p in refused],
            "captured_excerpt": "; ".join(f"{p['url']} (HTTP {p['refused_status']}, read via {p['fetched_via']})" for p in refused[:3]),
            "explanation": "The store refused our checker before any fallback reader was used. AI crawlers that fetch the same way are likely refused too.",
            "remediation_before": f"HTTP {refused[0]['refused_status']} on {refused[0]['url']}",
            "remediation_after": "Check the bot protection or rate limits on your store or CDN, and allow verified search and AI crawlers.",
            "acceptance_criteria": "Every crawled page returns HTTP 200 to a plain fetch.",
        })

    noindex_pages = [p for p in crawled_pages if p["status_code"] == 200 and p.get("noindex")]
    if noindex_pages:
        ex = noindex_pages[0]
        issues.append({
            "id": "iss_noindex",
            "severity": "critical",
            "category": "noindex",
            "title": f"{len(noindex_pages)} page(s) tell search engines not to index them",
            "affected_urls": [p["url"] for p in noindex_pages],
            "captured_excerpt": f"{ex['url']}: meta robots='{ex.get('robots_meta') or ''}' X-Robots-Tag='{ex.get('x_robots_tag') or ''}'",
            "explanation": "A noindex tag or header keeps the page out of Google, Bing and the AI answers built on them.",
            "remediation_before": f"<meta name=\"robots\" content=\"{ex.get('robots_meta') or 'noindex'}\">",
            "remediation_after": "Remove noindex from pages shoppers should find (check theme.liquid, SEO apps and the X-Robots-Tag header).",
            "acceptance_criteria": "No product, collection, blog or page URL carries noindex in its meta robots tag or X-Robots-Tag header.",
        })

    js_only = [p for p in crawled_pages if p["status_code"] == 200 and p.get("fetched_via") == "direct"
               and not p.get("is_utility") and p["word_count"] < 40]
    if js_only:
        ex = js_only[0]
        issues.append({
            "id": "iss_raw_html",
            "severity": "high",
            "category": "raw_html",
            "title": f"{len(js_only)} page(s) show almost no text without JavaScript",
            "affected_urls": [p["url"] for p in js_only],
            "captured_excerpt": f"{ex['url']}: {ex['word_count']} words in the raw HTML",
            "explanation": "Most AI crawlers do not run JavaScript, so these pages look empty to them.",
            "remediation_before": f"{ex['word_count']} words in the raw HTML of {ex['url']}",
            "remediation_after": "Render the product name, description, price and key facts in the theme's Liquid HTML, not only in a JavaScript app block.",
            "acceptance_criteria": "Each page shows its main text in the raw HTML (view-source).",
        })

    no_price = [p for p in crawled_pages if p.get("price_in_text") is False]
    if no_price:
        issues.append({
            "id": "iss_price_text",
            "severity": "high",
            "category": "price_text",
            "title": f"{len(no_price)} product page(s) have no price in plain text",
            "affected_urls": [p["url"] for p in no_price],
            "captured_excerpt": f"No price found in the raw HTML text of {no_price[0]['url']}",
            "explanation": "When the price is only in an image, a script or JSON-LD, AI answers quote old prices from other sites instead.",
            "remediation_before": "Price shown only after JavaScript runs, or only in structured data",
            "remediation_after": '<span class="price">{{ product.price | money }}</span>',
            "acceptance_criteria": "Every product page shows its price as text in the raw HTML.",
        })

    lastmod = aeo_site.lastmod_summary(len(sitemap_urls), sitemap_lastmods)
    if sitemap_present and sitemap_urls and ((lastmod["lastmod_coverage_pct"] or 0) < 50 or lastmod["all_same_date"]):
        issues.append({
            "id": "iss_sitemap_dates",
            "severity": "medium",
            "category": "sitemap",
            "title": ("Sitemap dates look fake (every page has the same date)" if lastmod["all_same_date"]
                      else f"Only {lastmod['urls_with_lastmod']} of {len(sitemap_urls)} sitemap pages have a last-updated date"),
            "affected_urls": sorted(seen_sm),
            "captured_excerpt": f"{lastmod['urls_with_lastmod']} dated URLs, {lastmod['distinct_lastmod_dates']} distinct dates, newest {lastmod['newest_lastmod'] or 'none'}",
            "explanation": "Real last-updated dates tell crawlers which pages changed. Missing or identical dates make freshness useless.",
            "remediation_before": "<url><loc>...</loc></url>",
            "remediation_after": "<url><loc>...</loc><lastmod>YYYY-MM-DD of the last real edit</lastmod></url>",
            "acceptance_criteria": "Most sitemap URLs carry a <lastmod> that matches the page's last real change.",
        })

    if not llms_info["present"]:
        issues.append({
            "id": "iss_llms_txt",
            "severity": "low",
            "category": "llms_txt",
            "title": "No /llms.txt file",
            "affected_urls": [f"{base}/llms.txt"],
            "captured_excerpt": f"GET {base}/llms.txt -> HTTP {llms_info['status_code']}",
            "explanation": (
                "An /llms.txt file is a short index of your products, prices and policies for AI tools. It is cheap to add "
                "and helps coding agents more than shopping answers. Do not expect it to move answers by itself. "
                "On Shopify, upload the file under Content > Files, then add a URL redirect from /llms.txt to it."
            ),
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
    answer_share = sum(1 for b in answer_bots if b["status"] == "allowed") / max(1, len(answer_bots))
    pts_ai = round(15 * answer_share)
    product_checked = [p for p in crawled_pages if p.get("price_in_text") is not None]
    price_share = (sum(1 for p in product_checked if p["price_in_text"]) / len(product_checked)) if product_checked else 1.0
    readable_share = (sum(1 for p in ok_pages if not p.get("noindex") and p["word_count"] >= 40) / n_ok) if ok_pages else 0.0

    health_score = max(0, min(100, pts_http + pts_meta + pts_depth + pts_schema + pts_ai))
    # AI readiness: can answer bots reach the store, read its text and prices, and parse its schema? llms.txt is a
    # small extra, because on its own it rarely changes answers.
    ai_readiness_score = max(0, min(100, round(
        40 * answer_share + (0 if cdn["blocked"] else 15) + 15 * readable_share + 10 * price_share
        + 15 * (schema_ok_cnt / n_ok) + (5 if llms_info["present"] else 0)
    )))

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
        "cdn": cdn,
        "llms_txt_check": llms_info,
        "sitemap": {"present": sitemap_present, "url_count": len(sitemap_urls), "sitemaps": sorted(seen_sm), **lastmod},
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
        "store_publish": _store_publish_status(root),
        "updated_at": st.get("updated_at"),
    }


def _store_publish_status(root: Path) -> dict:
    """Can a draft be sent to the store? Never includes the token."""
    from core.connect import store_write
    try:
        return store_write.publish_status(root)
    except Exception:
        return {"ready": False, "platform": "", "reason": "The store connection could not be read. Check connections.yaml."}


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
        desk_common.load_template("seo", "article.html")
        .replace("__TITLE__", _html.escape(title))
        .replace("__LD_SCRIPT__", ld_script)
        .replace("__ACCENT__", accent)
        .replace("__BODY_HTML__", body_html)
    )


def _build_free_tool_html(truth: dict, title: str, keyword: str, product: dict, json_ld) -> str:
    """Build a self-contained interactive HTML + JS recommendation & value calculator widget."""
    from core.http_client import validate_href_scheme
    brand = truth["brand_name"]
    accent = next((c["hex"] for c in truth["colors"] if c.get("hex")), "#2541B2")
    catalog = truth["catalog"] or [product]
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
    cur_sym = "Rs " if truth["currency"] == "INR" else f"{truth['currency']} "
    usps = truth["usps"][:3] or ["Durability & materials", "Daily convenience", "Value & longevity"]
    options_html = "".join(f'        <option value="{i}">{_html.escape(u[:65])}</option>\n' for i, u in enumerate(usps))
    return _clean_text(
        desk_common.load_template("seo", "free_tool.html")
        .replace("__TITLE__", _html.escape(title))
        .replace("__LD_SCRIPT__", ld_script)
        .replace("__ACCENT__", accent)
        .replace("__BRAND__", _html.escape(brand))
        .replace("__CATEGORY__", _html.escape(truth["category"]))
        .replace("__KEYWORD__", _html.escape(keyword))
        .replace("__OPTIONS_HTML__", options_html)
        .replace("__SKUS_JSON__", skus_json)
        .replace("__CUR_JSON__", json.dumps(cur_sym))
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


def _draft_body_html(rec: dict) -> str:
    """The body Shopify gets: the article HTML plus its JSON-LD (free tools keep their own HTML)."""
    if rec.get("content_type") == "free_tool":
        return _clean_text(str(rec.get("html") or ""))
    body = _md_to_html_body(rec.get("markdown") or "")
    ld = rec.get("json_ld")
    if ld:
        body += ('\n<script type="application/ld+json">' +
                 json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>")
    return _clean_text(body)


def publish_content_draft(root: Path, asset_id: str, *, confirm: bool, kind: str = "article", transport=None) -> dict:
    """Send a Content Studio asset to the Shopify store as an UNPUBLISHED draft (a page or a blog post).

    The owner's click is the approval: without confirm=True nothing is sent. Idempotent: once an asset has a draft
    in the store, a second call sends nothing and returns the draft it already made. Never publishes anything live.
    """
    from core.connect import store_write
    root = Path(root)
    if confirm is not True:
        raise ValueError("Not sent. Sending a draft to your store needs your click on Send to store as a draft.")
    kind = str(kind or "").strip().lower()
    if kind in ("blog", "post", "blog_post"):
        kind = "article"
    if kind not in store_write.KINDS:
        raise ValueError("Pick page or article (blog post)")
    st = _load_content_state(root)
    assets = list(st.get("assets") or [])
    rec = next((a for a in assets if a.get("id") == asset_id), None)
    if not rec:
        raise ValueError(f"Content asset '{asset_id}' not found")
    if (rec.get("shopify_draft") or {}).get("id"):
        return {"ok": True, "already": True, "draft": rec["shopify_draft"], "asset": rec}
    truth = _brand_truth(root)
    handle = _safe_slug(rec.get("slug") or rec.get("title") or "draft")
    tags = [t for t in (rec.get("content_type"), rec.get("target_keyword"), rec.get("product")) if t]
    try:
        draft = store_write.create_draft(
            root, kind, _clean_text(rec.get("title") or ""), _draft_body_html(rec), handle=handle, tags=tags,
            seo_title=_clean_text(rec.get("meta_title") or ""), seo_description=_clean_text(rec.get("meta_description") or ""),
            transport=transport, author=_clean_text(truth.get("brand_name") or ""),
        )
    except store_write.AccessDenied as e:
        raise ValueError(str(e)) from None
    rec["shopify_draft"] = {**draft, "created_at": _now_iso()}
    rec["updated_at"] = _now_iso()
    st["assets"] = assets
    _save_content_state(root, st)
    return {"ok": True, "already": False, "draft": rec["shopify_draft"], "asset": rec}
