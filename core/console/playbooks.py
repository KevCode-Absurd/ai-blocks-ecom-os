"""Living Brand Playbooks & Ad Copy RAG Repository for Playbook-Driven Autonomous Launch (PRD-playbook-launch-v4.md).

Stored per brand under clients/<brand>/playbooks/ (gitignored):
  config.json            source URLs (master ad copy Google Doc, website), primary metric (roas|poas), refresh cadence
  ad_copy_doc.md         local export of the brand's master ad copy Google Doc (via gdrive CLI or public link)
  ad_copy_repo.json      scraped ad copies from the last 60 days + all-time top performers (from main.meta_creatives)
  website_context.json   live promos, offers, categories & trust signals scraped from the brand's website
  <playbook_id>.md       6 living, editable playbooks:
                           ad_copy, creative_formats, placements, audiences, budgets_structure, live_context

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
    ("ad_copy", "Ad Copy & Structure", "Voice, hooks, formatting, length, power words, trust bullets & active promo framing"),
    ("creative_formats", "Creative Formats & Grouping", "Video vs Static vs Carousel strategies, aspect ratios (9:16 vs 4:5/1:1) & multi-asset clustering"),
    ("placements", "Placements & Enhancements", "Winning vs excluded placements per format; all Meta Advantage+ enhancements locked OFF"),
    ("audiences", "Audiences & Demographics", "Broad, Retargeting & Lookalike performance, age/gender sweet spots & buyer exclusions"),
    ("budgets_structure", "Budgets & Structure", "CBO vs ABO, surviving launch budget, scaling steps, ads per ad set & naming convention"),
    ("live_context", "Live Promos & Website", "Active offers from the brand website & current 60-day running campaign themes"),
]
PLAYBOOK_IDS = {k for k, _, _ in PLAYBOOK_META}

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
    out = {
        "ad_copy_doc_url": str(cfg.get("ad_copy_doc_url") or ""),
        "website_url": str(cfg.get("website_url") or default_url),
        "primary_metric": str(cfg.get("primary_metric") or "roas") if cfg.get("primary_metric") in ("roas", "poas") else "roas",
        "auto_refresh_days": int(cfg.get("auto_refresh_days") or 7),
        "last_refreshed_at": cfg.get("last_refreshed_at"),
        "doc_synced_at": cfg.get("doc_synced_at"),
        "website_synced_at": cfg.get("website_synced_at"),
        "edited": dict(cfg.get("edited") or {}),
    }
    return out


def save_config(root: Path, patch: dict) -> dict:
    cur = load_config(root)
    for k in ("ad_copy_doc_url", "website_url", "primary_metric", "auto_refresh_days", "last_refreshed_at",
              "doc_synced_at", "website_synced_at"):
        if k in patch and patch[k] is not None:
            cur[k] = patch[k]
    if cur["primary_metric"] not in ("roas", "poas"):
        cur["primary_metric"] = "roas"
    try:
        cur["auto_refresh_days"] = max(1, min(90, int(cur["auto_refresh_days"])))
    except (TypeError, ValueError):
        cur["auto_refresh_days"] = 7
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

def scrape_ad_copy_repo(root: Path, days_recent: int = 60) -> dict:
    """Pull all running/recent (last 60d) and top-performing historical ad copies from DuckDB into ad_copy_repo.json."""
    root = Path(root)
    items: list[dict] = []
    recent_cutoff = (date.today() - timedelta(days=days_recent)).isoformat()
    try:
        con = api._ro(root)  # noqa: SLF001
        try:
            df = con.execute("""
                SELECT c.ad_id, c.ad_name, c.campaign_name, c.format,
                       c.primary_text, c.headline, c.description, c.cta, c.video_lengths_s,
                       SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                       SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS revenue,
                       SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purchases,
                       SUM(TRY_CAST(m.link_clicks AS DOUBLE)) AS clicks,
                       SUM(TRY_CAST(m.impressions AS DOUBLE)) AS impressions,
                       MIN(m.date) AS first_date,
                       MAX(m.date) AS last_date
                FROM main.meta_creatives c
                JOIN main.meta_daily_insights m ON m.entity_id = c.ad_id AND m.level = 'ad'
                WHERE c.primary_text IS NOT NULL AND length(trim(c.primary_text)) >= 15
                GROUP BY c.ad_id, c.ad_name, c.campaign_name, c.format,
                         c.primary_text, c.headline, c.description, c.cta, c.video_lengths_s
                HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) >= 500
                ORDER BY spend DESC
                LIMIT 250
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


# ------------------------------------------------------------------ 3. Live Website Context Scraper

def sync_website_context(root: Path, url: str | None = None) -> dict:
    """Pull active offers, sale banners, trust props & categories from the brand's website."""
    cfg = load_config(root)
    site = str(url if url is not None else cfg.get("website_url") or "").strip()
    if not site or not re.match(r"^https?://", site, re.I):
        return _read_json(_dir(root) / "website_context.json", {"url": site, "offers": [], "trust_signals": [], "categories": []})
    out = {"url": site, "synced_at": datetime.now().isoformat(timespec="seconds"), "title": "", "description": "",
           "offers": [], "trust_signals": [], "categories": []}
    try:
        req = urllib.request.Request(site, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            html = r.read().decode("utf-8", "replace")
        if m := re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S):
            out["title"] = re.sub(r"\s+", " ", m.group(1)).strip()[:160]
        if m := re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', html, re.I):
            out["description"] = re.sub(r"\s+", " ", m.group(1)).strip()[:320]
        txt = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.I | re.S)
        txt = re.sub(r"&amp;", "&", re.sub(r"\s+", " ", txt))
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
        _write_json(_dir(root) / "website_context.json", out)
        save_config(root, {"website_url": site, "website_synced_at": out["synced_at"]})
    except Exception as e:  # noqa: BLE001
        prev = _read_json(_dir(root) / "website_context.json", None)
        if prev:
            return prev
        out["error"] = str(e)[:160]
    return out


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


def retrieve_similar_copies(root: Path, query: str, fmt: str | None = None, k: int = 6) -> list[dict]:
    """Pure-Python TF-IDF cosine similarity search across warehouse ad copies + master Google Doc chunks."""
    repo = _read_json(_dir(root) / "ad_copy_repo.json", {}).get("items") or []
    docs = _doc_chunks(root)
    corpus = []
    for it in repo:
        txt = f"{it.get('campaign_name','')} {it.get('ad_name','')} {it.get('headline','')} {it.get('primary_text','')} {it.get('format','')}"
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

    for it, toks, src in corpus:
        dv = tfidf(toks)
        dnorm = math.sqrt(sum(v * v for v in dv.values())) or 1.0
        sim = sum(qv.get(t, 0.0) * v for t, v in dv.items()) / (qnorm * dnorm) if qv else 0.0
        # Boost high-ROAS warehouse winners, recent 60d ads, and matching format
        roas = float(it.get("roas") or 0)
        boost = 0.0
        if src == "warehouse":
            boost += min(0.28, roas * 0.04)
            if it.get("recent_60d"):
                boost += 0.08
            if fmt_l and fmt_l in str(it.get("format") or "").lower():
                boost += 0.12
        else:
            boost += 0.05  # keep brand doc voice examples strongly represented
        score = sim + boost
        scored.append((score, sim, src, it))

    scored.sort(key=lambda x: -x[0])
    # Balance: ensure both top warehouse winners and top master doc examples appear when available
    picked, seen = [], set()
    w_cnt = d_cnt = 0
    for score, sim, src, it in scored:
        key = str(it.get("primary_text") or "")[:60].lower()
        if key in seen:
            continue
        if src == "warehouse" and w_cnt >= max(2, k - 2) and any(s == "doc" for _, _, s, _ in scored):
            continue
        if src == "doc" and d_cnt >= max(2, k // 2) and any(s == "warehouse" for _, _, s, _ in scored):
            continue
        seen.add(key)
        if src == "warehouse":
            w_cnt += 1
        else:
            d_cnt += 1
        picked.append({**it, "source": src, "similarity": round(sim, 3), "score": round(score, 3)})
        if len(picked) >= k:
            break
    return picked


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


def _build_deterministic_playbooks(root: Path, repo: dict, site: dict, cfg: dict) -> dict[str, str]:
    """Generate all 6 playbooks deterministically from real DuckDB performance, ad copy repo, and website facts."""
    d = launch.defaults(root)
    data = d.get("data") or {}
    ins = d.get("insight") or {}
    camp = d.get("campaign") or {}
    adset = d.get("adset") or {}
    naming = d.get("naming") or {}
    items = repo.get("items") or []
    winners = sorted([x for x in items if (x.get("spend") or 0) >= 3000], key=lambda x: -(x.get("roas") or 0))[:10]
    recent = [x for x in items if x.get("recent_60d")][:12]
    recent_camps = list(dict.fromkeys(x.get("campaign_name") for x in recent if x.get("campaign_name")))[:8]

    # Check board data for deeper format/hook/angle breakdown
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

    # 1. Ad Copy Playbook (deterministic baseline)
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

    # 2. Creative Formats & Grouping Playbook
    fmt_lines = _chart_lines(what_b, "formats", 6)
    hook_lines = _chart_lines(what_b, "hook_type", 5)
    angle_lines = _chart_lines(what_b, "angle", 5)
    creative_md = "\n".join([
        "# Creative Formats & Grouping Playbook",
        "",
        "## Performance by Format",
        *(fmt_lines or ["- Evaluate Video, Single Image, Carousel, and Catalogue separately so Meta optimizes delivery cleanly."]),
        "",
        "## Multi-Creative Organization Rules (Autonomous Grouping)",
        "- **9:16 Vertical (Video/Image)**: Route into dedicated **Reels & Stories** ad sets (`instagram:reels`, `instagram:story`, `facebook:facebook_reels`, `facebook:story`) so vertical media fills full screen with zero awkward feed cropping.",
        "- **4:5 & 1:1 Portrait/Square**: Route into dedicated **Feeds & Explore** ad sets (`instagram:stream`, `facebook:feed`, `instagram:explore`, `instagram:profile_feed`).",
        "- **Mixed Formats Dropped Together**: Split Video vs Static or 9:16 vs Feed into separate ad sets under one CBO campaign when ≥ 2 aspect families are uploaded, targeting 3–6 ads per ad set.",
        "",
        "## Top Hooks & Angles",
        *(hook_lines[:3] or []),
        *(angle_lines[:3] or []),
    ])

    # 3. Placements & Enhancements Playbook
    inc_pl = [f"- **Keep**: {x['label']} ({x.get('value')}×)" for x in (where_b.get("include") or [])[:6]]
    exc_pl = [f"- **Exclude**: {x['label']} ({x.get('value')}×)" for x in (where_b.get("exclude") or [])[:6]]
    losing = data.get("placements_losing") or []
    lose_lines = [f"- **{x['placement']}**: {x.get('why')}" for x in losing[:5]]
    placements_md = "\n".join([
        "# Placements & Enhancements Playbook",
        "",
        "## Data-Backed Placement Rules",
        f"- {(ins.get('placements') or {}).get('text') or 'Use manual placements; never leave Advantage+ Placements unrestricted.'}",
        *inc_pl,
        *exc_pl,
        *lose_lines,
        "",
        "## Permanently Excluded Placements",
        "- Audience Network, Messenger, Threads, WhatsApp Status, Right Column, Search, In-Stream Video, Reels Overlay, Notifications.",
        "",
        "## Meta Advantage+ Creative Enhancements: LOCKED OFF",
        "- Every ad explicitly sends `degrees_of_freedom_spec` with `OPT_OUT` across all 22 Meta enhancements including `text_translation`, `text_optimizations`, `standard_enhancements`, `advantage_plus_creative`, `enhance_cta`, `music`, `image_touchups`, `image_uncrop`, `video_auto_crop`, and `adapt_to_placement`.",
    ])

    # 4. Audiences & Demographics Playbook
    aud_lines = _chart_lines(who_b, "audiences", 5)
    age_lines = _chart_lines(who_b, "age_gender", 6)
    audiences_md = "\n".join([
        "# Audiences & Demographics Playbook",
        "",
        "## Audience Tier Performance",
        f"- {(ins.get('audience') or {}).get('text') or (d.get('why') or {}).get('audience') or 'Broad leads prospecting scale; Retargeting captures warm intent.'}",
        *aud_lines,
        "",
        "## Demographics & Age Ranges",
        f"- {(ins.get('age_gender') or {}).get('text') or (d.get('why') or {}).get('age_gender') or ''}",
        f"- Default launch demographic: **{adset.get('gender', 'women').title()}**, ages **{adset.get('age_min', 25)}–{adset.get('age_max', 65)}**, Advantage+ Audience **OFF** (`ADVERTISER_REQUESTED_OFF`).",
        *age_lines,
        "",
        "## Exclusions & Funnel Routing",
        f"- Prospecting (TOF/MOF) ALWAYS excludes past-buyer custom audiences ({len(adset.get('exclusions') or [])} buyer audiences locked in defaults).",
        "- Offer/review/urgency creatives route cleanly to **BOF Retargeting** (180d Website Visitors + ATC + 365d IG/FB Engagers, excluding buyers).",
    ])

    # 5. Budgets & Campaign Structure Playbook
    how_facts = [f"- **{x['label']}**: {x['value']} ({x.get('sub','')})" for x in (how_b.get("facts") or [])]
    budgets_md = "\n".join([
        "# Budgets & Campaign Structure Playbook",
        "",
        "## Default Architecture",
        f"- **Budget Level**: **{camp.get('budget_level', 'CBO')}** — {(d.get('why') or {}).get('structure') or ''}",
        f"- **Launch Daily Budget**: **₹{int(camp.get('daily_budget') or 5000):,}/day** — {(d.get('why') or {}).get('budget') or ''}",
        f"- **Optimization Goal**: **{(d.get('setup') or {}).get('optimization_goal', 'VALUE')}** — {(d.get('why') or {}).get('optimisation') or ''}",
        f"- **Primary Metric Priority**: **{cfg.get('primary_metric', 'roas').upper()}** (secondary supporting check: {'Profit Margin / POAS' if cfg.get('primary_metric') == 'roas' else 'ROAS'})",
        f"- **Break-even ROAS**: **{data.get('breakeven_roas', '—')}×**",
        f"- **Naming Convention**: `{naming.get('template', '{prefix} - {stage} - {name} - {dd/mm}')}` (prefix `{naming.get('prefix', '')}`)",
        *how_facts,
        "",
        "## Scaling & Density Guardrails",
        f"- {(ins.get('structure') or {}).get('text') or 'Prefer 3–6 ads per ad set for faster Meta learning.'}",
        f"- {(ins.get('budget') or {}).get('text') or 'Keep budget raises within 20% per step.'}",
    ])

    # 6. Live Promos & Website Context Playbook
    offers = site.get("offers") or []
    trust = site.get("trust_signals") or []
    live_md = "\n".join([
        "# Live Promos & Website Context",
        "",
        f"- **Website**: {site.get('url') or 'Not set'}",
        f"- **Synced**: {site.get('synced_at') or 'Never'}",
        "",
        "## Active Website Promos & Seasonal Framing",
        *([f"- {o}" for o in offers] or ["- No explicit sale banner detected on homepage right now; use evergreen positioning."]),
        "",
        "## Verified Brand Trust Propositions",
        *([f"- {t}" for t in trust] or ["- Keep trust claims grounded in confirmed website policies."]),
        "",
        "## Active / Recent 60-Day Campaign Themes",
        *([f"- {c}" for c in recent_camps] or ["- No active campaigns in the last 60 days."]),
    ])

    return {
        "ad_copy": ad_copy_md,
        "creative_formats": creative_md,
        "placements": placements_md,
        "audiences": audiences_md,
        "budgets_structure": budgets_md,
        "live_context": live_md,
    }


def refresh_all(root: Path, body: dict | None = None) -> dict:
    """Pull Ad Copy Doc + scrape warehouse ad copies + scrape website + regenerate all 6 playbooks."""
    root = Path(root)
    body = body or {}
    cfg = load_config(root)
    if body.get("ad_copy_doc_url") is not None or body.get("website_url") is not None or body.get("primary_metric") is not None:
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
    """Auto-build initial playbooks fast on first visit if none exist yet (never spawns Claude silently)."""
    pdir = _dir(root)
    if not (pdir / "ad_copy.md").exists():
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


def compact_context_for_launch(root: Path, query: str, fmt: str | None = None, k_rag: int = 6) -> dict:
    """Compact digest of all 6 playbooks + RAG-retrieved winning copies for Autonomous Launch."""
    ensure_initialized(root)
    pdir = _dir(root)
    books = {}
    for pid, _, _ in PLAYBOOK_META:
        p = pdir / f"{pid}.md"
        if p.exists():
            books[pid] = p.read_text(encoding="utf-8")[:2200]
    rag = retrieve_similar_copies(root, query, fmt=fmt, k=k_rag)
    site = _read_json(pdir / "website_context.json", {})
    cfg = load_config(root)
    return {"playbooks": books, "similar_copies": rag, "website": site, "config": cfg}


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
