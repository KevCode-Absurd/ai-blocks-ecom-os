"""Brand Grounding Engine, Reference Script Store & AI Copy Blacklist Linter (Phase 8 / T8.3).

Unifies all brand truth sources into a bounded, deterministic grounding packet:
  - Canonical 9-file Living Brand Brain (`brand_brain.compile_context`) + `brand_brain.json` + `brand_theme.json`
  - Historical Ads Manager copy corpus (`playbooks/ad_copy_repo.json`, `playbooks/ad_copy.md`,
    `playbooks/ad_copy_doc.md`, and read-only DuckDB `meta_creatives` / `meta_daily_insights`)
  - Creative intelligence (`playbooks/creative_analysis.json`, `creative_library/tags_v2/*.json`,
    `playbooks/creative_archetypes.md`, `playbooks/creative_formats.md`, `playbooks/demographics.md`)
  - Storefront truth (`playbooks/website_context.json`, `playbooks/site_catalog.json`,
    and latest snapshot in `outputs/landing_desk/site_snapshots/`)
  - User-uploaded past scripts & shoots (`brand_brain/reference_scripts.json`)
  - Proven experiment winners/losers (`outputs/desk/recursive_experiments.json`)

Also provides deterministic copy quality linting and slop cleanup enforcing `ai-copy-blacklist.md`:
  - Zero em dashes (`\\u2014`) across all generated and returned text.
"""

from __future__ import annotations

import json
import re
import secrets
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from core.engine import brand_brain
from core.engine import currency as _cur

EM_DASH = "\u2014"

ALLOWED_SCRIPT_KINDS: tuple[str, ...] = (
    "video_script",
    "ad_copy",
    "influencer_script",
    "shoot_notes",
    "url_sample",
)

_STOP_WORDS = {
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "for", "with",
    "is", "are", "was", "were", "be", "been", "by", "at", "as", "it", "this",
    "that", "from", "your", "you", "we", "our", "they", "their", "if", "then",
    "than", "into", "over", "under", "about", "just", "only", "can", "will",
}

_PARALLEL_TRIGGER_OPENERS = {
    "more", "less", "fewer", "same", "different", "no", "zero", "every",
    "never", "always", "stop", "start", "better", "faster", "stronger",
    "easier", "cleaner", "built", "crafted", "made", "designed", "real",
    "pure", "just", "only", "skip", "keep",
}

_COMMON_NON_STACK_OPENERS = {
    "a", "an", "the", "i", "we", "you", "it", "they", "he", "she",
    "this", "that", "there", "here", "and", "but", "if", "when", "for",
    "with", "in", "on", "after", "before", "while", "since",
}

_COMMON_2WORD_NON_STACK = {
    ("i", "am"), ("i", "was"), ("i", "have"), ("we", "are"), ("we", "were"),
    ("you", "can"), ("you", "will"), ("it", "is"), ("this", "is"), ("there", "is"),
    ("there", "are"), ("if", "you"), ("when", "you"),
}

_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

_RHETORICAL_OPENER_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?im)(?:^|[.!?]\s+|\n)but what does that (?:actually|really) mean\??",
     "Replace rhetorical transition with a direct declarative statement."),
    (r"(?im)(?:^|[.!?]\s+|\n)so,?\s+how does (?:it|this|that) (?:actually )?work\??",
     "Open the mechanism section with how the product works directly."),
    (r"(?im)(?:^|[.!?]\s+|\n)here'?s the (?:truth|reality|secret|catch|kicker|deal|reason)\s*[:.]?",
     "Lead straight into the proof or fact without a throat-clearing opener."),
    (r"(?im)(?:^|[.!?]\s+|\n)want to know (?:why|how|the secret)\??",
     "State the reason or result directly instead of asking a rhetorical question."),
    (r"(?im)(?:^|[.!?]\s+|\n)(?:does that )?sound familiar\??",
     "Describe the buyer's exact situation with concrete specifics."),
    (r"(?im)(?:^|[.!?]\s+|\n)what if (?:i|we) told you\b",
     "Drop the filler lead-in and state the claim with proof."),
    (r"(?im)(?:^|[.!?]\s+|\n)why does (?:this|that|it) matter\??",
     "State the customer consequence directly."),
)

_SLOP_CLICHE_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (r"\blet'?s dive (?:right )?(?:in|into)\b", "let's dive in",
     "Cut filler opener and start with the core point."),
    (r"\bhere'?s the thing\b[:,.]?", "here's the thing",
     "Delete throat-clearing phrase and lead with the fact."),
    (r"\bat the end of the day\b[,]?", "at the end of the day",
     "Cut cliché summary phrase and state the concrete takeaway."),
    (r"\bin today'?s (?:fast[- ]paced|digital|modern|busy)\s+(?:world|landscape|era)\b[,]?",
     "in today's fast-paced world",
     "Replace generic scene-setting with a specific buyer problem."),
    (r"\bgame[- ]changer\b", "game-changer",
     "Replace buzzword with a measurable result or craft detail."),
    (r"\belevate your\b", "elevate your",
     "Use concrete action language instead of 'elevate your'."),
    (r"\bunleash\b", "unleash",
     "Replace hype verb with specific product benefit."),
    (r"\brevolutionary\b", "revolutionary",
     "Replace hype claim with specific material, build, or metric."),
    (r"\bunlock the secrets?\b", "unlock the secret",
     "State the specific mechanism instead of 'unlock the secret'."),
    (r"\bseamlessly\b", "seamlessly",
     "Cut generic adverb or show how the workflow actually runs."),
    (r"\bdelve(?:\s+into)?\b", "delve",
     "Replace AI cliché 'delve' with plain language."),
    (r"\btapestry\b", "tapestry",
     "Replace AI metaphor 'tapestry' with concrete wording."),
    (r"\btestament\b", "testament",
     "Replace 'testament' with direct evidence or review quote."),
    (r"\bmore on that later\b[.!]?", "more on that later",
     "Cut delay teaser or state the point now."),
    (r"\bbut wait,?\s+there'?s more\b[.!]?", "but wait, there's more",
     "Cut infomercial filler unless intentionally ironic."),
    (r"\bwhether you(?:'re| are) (?:a|an)\b[^.!?\n]{1,50}\bor (?:a|an)\b",
     "whether you're a X or a Y",
     "Pick one specific avatar and speak directly to their situation."),
)

_HEDGING_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bcould potentially\b", "Replace 'could potentially' with direct proven capability."),
    (r"\bin many cases\b", "Replace vague qualifier with exact scope or condition."),
    (r"\bmight\b", "Replace hedging 'might' with direct conviction backed by proof."),
    (r"\boften\b", "Replace vague 'often' with specific cadence or evidence."),
    (r"\busually\b", "Replace vague 'usually' with concrete fact."),
)


def _clean_text(val: Any) -> str:
    s = brand_brain.strip_em_dashes(str(val or ""))
    s = re.sub(r"[ \t]{2,}", " ", s)
    return s.strip()


def _clean_obj(obj: Any) -> Any:
    """Recursively strip all \\u2014 em dashes from returned structures."""
    if isinstance(obj, str):
        return brand_brain.strip_em_dashes(obj)
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _read_json(path: Path, default: Any) -> Any:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            pass
    return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = _clean_obj(data)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _ref_scripts_path(root: Path) -> Path:
    return Path(root) / "brand_brain" / "reference_scripts.json"


def _dedupe_strs(items: list[str], *, limit: int | None = None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = _clean_text(raw)
        if not s:
            continue
        key = re.sub(r"\s+", " ", s.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
        if limit is not None and len(out) >= limit:
            break
    return out


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]{2,}", str(text or "").lower()) if t not in _STOP_WORDS]


def _normalize_cta(raw: str) -> str:
    s = _clean_text(raw)
    if not s:
        return ""
    if "_" in s and s.upper() == s:
        s = s.replace("_", " ").title()
    return s[:64]


def _first_hook_line(text: str) -> str:
    s = _clean_text(text)
    if not s:
        return ""
    for line in s.splitlines():
        ln = re.sub(r"^[#>*\-•\d.\s]+", "", line).strip()
        if len(ln) >= 8:
            # First sentence or full short line
            m = re.match(r"^(.{8,140}?[.!?])(?:\s|$)", ln)
            return (m.group(1) if m else ln[:140]).strip()
    return s[:140].strip()


# ------------------------------------------------------------------ Reference Scripts Store

def _normalize_script_entry(raw: dict) -> dict:
    created = str(raw.get("created_at") or _now_iso()).strip()
    kind = str(raw.get("kind") or "video_script").strip().lower()
    if kind not in ALLOWED_SCRIPT_KINDS:
        kind = "video_script"
    return _clean_obj({
        "id": str(raw.get("id") or "").strip(),
        "title": str(raw.get("title") or "").strip(),
        "kind": kind,
        "product": str(raw.get("product") or "").strip(),
        "platform": str(raw.get("platform") or "").strip(),
        "script_text": str(raw.get("script_text") or "").strip(),
        "hook": str(raw.get("hook") or "").strip(),
        "cta": str(raw.get("cta") or "").strip(),
        "source_url": str(raw.get("source_url") or "").strip(),
        "performance_note": str(raw.get("performance_note") or "").strip(),
        "created_at": created,
    })


def list_reference_scripts(root: Path) -> list[dict]:
    """Return user-provided past scripts, shoot notes, and ad copy samples from brand_brain/reference_scripts.json."""
    p = _ref_scripts_path(Path(root))
    raw = _read_json(p, {"items": []})
    rows = raw if isinstance(raw, list) else (raw.get("items") or raw.get("scripts") or [] if isinstance(raw, dict) else [])
    out: list[dict] = []
    for r in rows:
        if isinstance(r, dict):
            out.append(_normalize_script_entry(r))
    return _clean_obj(out)


def upsert_reference_script(root: Path, payload: dict) -> dict:
    """Create or update a reference script / transcript / ad copy sample in brand_brain/reference_scripts.json."""
    root = Path(root)
    brand_brain.ensure_structure(root)
    data = dict(payload or {})

    raw_kind = data.get("kind")
    if raw_kind is not None and str(raw_kind).strip():
        kind = str(raw_kind).strip().lower()
        if kind not in ALLOWED_SCRIPT_KINDS:
            raise ValueError(
                f"Invalid script kind '{kind}'. Must be one of: {', '.join(ALLOWED_SCRIPT_KINDS)}"
            )
    else:
        kind = "video_script"

    existing_list = list_reference_scripts(root)
    req_id = str(data.get("id") or "").strip()
    existing_idx = next((i for i, item in enumerate(existing_list) if req_id and item.get("id") == req_id), None)
    prev = existing_list[existing_idx] if existing_idx is not None else {}

    title = _clean_text(data.get("title") if "title" in data else prev.get("title", ""))
    script_text = _clean_text(data.get("script_text") if "script_text" in data else prev.get("script_text", ""))
    hook = _clean_text(data.get("hook") if "hook" in data else prev.get("hook", ""))
    cta = _clean_text(data.get("cta") if "cta" in data else prev.get("cta", ""))
    source_url = _clean_text(data.get("source_url") if "source_url" in data else prev.get("source_url", ""))
    product = _clean_text(data.get("product") if "product" in data else prev.get("product", ""))
    platform = _clean_text(data.get("platform") if "platform" in data else prev.get("platform", ""))
    performance_note = _clean_text(
        data.get("performance_note") if "performance_note" in data else prev.get("performance_note", "")
    )

    if not any((title, script_text, hook, source_url)):
        raise ValueError("Provide at least a title, hook, script_text, or source_url")

    if not title:
        title = (hook or _first_hook_line(script_text) or source_url or kind)[:72]

    entry_id = req_id or prev.get("id") or f"ref_{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(3)}"
    created_at = str(prev.get("created_at") or data.get("created_at") or _now_iso()).strip()

    record = _clean_obj({
        "id": entry_id,
        "title": title,
        "kind": kind if raw_kind is not None or not prev else (prev.get("kind") or kind),
        "product": product,
        "platform": platform,
        "script_text": script_text,
        "hook": hook,
        "cta": cta,
        "source_url": source_url,
        "performance_note": performance_note,
        "created_at": created_at,
    })

    if existing_idx is not None:
        existing_list[existing_idx] = record
    else:
        existing_list.insert(0, record)

    _write_json(_ref_scripts_path(root), {"items": existing_list, "updated_at": _now_iso()})
    return _clean_obj({
        "ok": True,
        "item": record,
        "items": existing_list,
        "total": len(existing_list),
        **record,
    })


# ------------------------------------------------------------------ Grounding Packet Readers

def _read_duckdb_ad_copy(root: Path, limit: int = 24) -> list[dict]:
    db_path = Path(root) / "warehouse.duckdb"
    if not db_path.is_file():
        return []
    try:
        from core.memory.read_scope import ro
        con = ro(db_path)
        try:
            tbls = {
                r[0] for r in con.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
                ).fetchall()
            }
            if "meta_creatives" not in tbls:
                return []
            cre_cols = {
                r[0] for r in con.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'main' AND table_name = 'meta_creatives'"
                ).fetchall()
            }
            sel_name = "COALESCE(MAX(c.ad_name), '')" if "ad_name" in cre_cols else "''"
            sel_camp = "COALESCE(MAX(c.campaign_name), '')" if "campaign_name" in cre_cols else "''"
            sel_fmt = "COALESCE(MAX(c.format), '')" if "format" in cre_cols else "''"
            sel_hl = "COALESCE(MAX(c.headline), '')" if "headline" in cre_cols else "''"
            sel_pt = "COALESCE(MAX(c.primary_text), '')" if "primary_text" in cre_cols else "''"
            sel_cta = "COALESCE(MAX(c.cta), '')" if "cta" in cre_cols else "''"

            if "meta_daily_insights" in tbls:
                ins_cols = {
                    r[0] for r in con.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'main' AND table_name = 'meta_daily_insights'"
                    ).fetchall()
                }
                id_col = "ad_id" if "ad_id" in ins_cols else ("entity_id" if "entity_id" in ins_cols else "")
                if id_col:
                    q = f"""
                        SELECT c.ad_id,
                               {sel_name} AS ad_name,
                               {sel_camp} AS campaign_name,
                               {sel_fmt} AS format,
                               {sel_hl} AS headline,
                               {sel_pt} AS primary_text,
                               {sel_cta} AS cta,
                               SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                               SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purchases,
                               SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS revenue,
                               CASE WHEN SUM(TRY_CAST(m.spend AS DOUBLE)) > 0
                                    THEN SUM(TRY_CAST(m.purchase_value AS DOUBLE)) / SUM(TRY_CAST(m.spend AS DOUBLE))
                                    ELSE 0.0 END AS roas
                        FROM main.meta_creatives c
                        LEFT JOIN main.meta_daily_insights m
                          ON CAST(m.{id_col} AS VARCHAR) = CAST(c.ad_id AS VARCHAR)
                         AND m.level = 'ad'
                        GROUP BY c.ad_id
                        ORDER BY roas DESC NULLS LAST, spend DESC NULLS LAST
                        LIMIT {int(limit)}
                    """
                    rows = con.execute(q).fetchall()
                    out = []
                    for ad_id, ad_name, camp, fmt, hl, pt, cta, sp, pu, rv, roas in rows:
                        hl_s = _clean_text(str(hl or "").split("|||")[0])
                        pt_s = _clean_text(str(pt or "").split("|||")[0])
                        if not (hl_s or pt_s or ad_name):
                            continue
                        out.append({
                            "ad_id": str(ad_id or ""),
                            "ad_name": _clean_text(ad_name),
                            "campaign_name": _clean_text(camp),
                            "format": _clean_text(fmt),
                            "headline": hl_s,
                            "primary_text": pt_s,
                            "cta": _normalize_cta(cta or ""),
                            "spend": round(float(sp or 0), 2),
                            "purchases": int(round(float(pu or 0))),
                            "revenue": round(float(rv or 0), 2),
                            "roas": round(float(roas or 0), 2),
                            "source": "duckdb",
                        })
                    return out

            rows = con.execute(f"""
                SELECT ad_id,
                       {sel_name.replace('MAX(', '(')} AS ad_name,
                       {sel_camp.replace('MAX(', '(')} AS campaign_name,
                       {sel_fmt.replace('MAX(', '(')} AS format,
                       {sel_hl.replace('MAX(', '(')} AS headline,
                       {sel_pt.replace('MAX(', '(')} AS primary_text,
                       {sel_cta.replace('MAX(', '(')} AS cta
                FROM main.meta_creatives
                LIMIT {int(limit)}
            """).fetchall()
            out = []
            for ad_id, ad_name, camp, fmt, hl, pt, cta in rows:
                out.append({
                    "ad_id": str(ad_id or ""),
                    "ad_name": _clean_text(ad_name),
                    "campaign_name": _clean_text(camp),
                    "format": _clean_text(fmt),
                    "headline": _clean_text(str(hl or "").split("|||")[0]),
                    "primary_text": _clean_text(str(pt or "").split("|||")[0]),
                    "cta": _normalize_cta(cta or ""),
                    "spend": 0.0,
                    "purchases": 0,
                    "revenue": 0.0,
                    "roas": 0.0,
                    "source": "duckdb",
                })
            return out
        finally:
            con.close()
    except Exception:
        return []


def _parse_ad_copy_md(path: Path) -> dict[str, list[str]]:
    headlines: list[str] = []
    hooks: list[str] = []
    bodies: list[str] = []
    insights: list[str] = []
    if not path.is_file():
        return {"headlines": headlines, "hooks": hooks, "bodies": bodies, "insights": insights}
    text = _cur.words(brand_brain.strip_em_dashes(path.read_text(encoding="utf-8", errors="replace")))
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln.startswith("- "):
            continue
        item = ln[2:].strip()
        # Pattern: **98.85× ROAS** (`video`, ...): *Headline* - Primary body
        m_ex = re.search(r"\*([^*]{4,140})\*\s*[-:]\s*(.+)$", item)
        if m_ex:
            hl = m_ex.group(1).strip()
            body = m_ex.group(2).strip()
            headlines.append(hl)
            hooks.append(_first_hook_line(body))
            bodies.append(body[:600])
        elif "ROAS" in item or "From your data" in item:
            insights.append(item)
    return {"headlines": headlines, "hooks": hooks, "bodies": bodies, "insights": insights}


def _parse_ad_copy_doc(path: Path, max_chunks: int = 16) -> dict[str, list[str]]:
    headlines: list[str] = []
    hooks: list[str] = []
    bodies: list[str] = []
    ctas: list[str] = []
    if not path.is_file():
        return {"headlines": headlines, "hooks": hooks, "bodies": bodies, "ctas": ctas}
    raw = _cur.words(brand_brain.strip_em_dashes(path.read_text(encoding="utf-8", errors="replace")))
    # Strip markdown image placeholders and backslash escapes
    cleaned = re.sub(r"!\[\]\[[^\]]*\]", "", raw)
    cleaned = cleaned.replace("\\!", "!").replace("\\#", "#")
    blocks = re.split(r"\n{2,}", cleaned)
    for blk in blocks:
        lines = [ln.strip().strip("*") for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        joined = " ".join(lines)
        if len(joined) < 20:
            continue
        if len(lines) >= 2 and len(lines[0]) <= 80 and not lines[0].startswith("#"):
            headlines.append(lines[0])
        m_cta = re.search(r"(?:CTA|Shop|Order|Explore|Discover|Claim|Get)\s*[:\-]?\s*([A-Za-z0-9 ]{3,40})", joined, re.I)
        if m_cta and len(m_cta.group(1).split()) <= 5:
            ctas.append(m_cta.group(1).strip())
        first = _first_hook_line(joined)
        if first:
            hooks.append(first)
        bodies.append(joined[:500])
        if len(bodies) >= max_chunks:
            break
    return {"headlines": headlines, "hooks": hooks, "bodies": bodies, "ctas": ctas}


def _sample_tags_v2(root: Path, max_files: int = 24) -> dict:
    tdir = Path(root) / "creative_library" / "tags_v2"
    if not tdir.is_dir():
        return {"total_files": 0, "sampled": 0, "distributions": {}, "samples": []}
    files = sorted(tdir.glob("*.json"))
    total = len(files)
    if total == 0:
        return {"total_files": 0, "sampled": 0, "distributions": {}, "samples": []}
    if total > max_files:
        step = total / max_files
        picked = [files[int(i * step)] for i in range(max_files)]
    else:
        picked = files
    counters: dict[str, Counter] = {}
    samples: list[dict] = []
    tracked_keys = (
        "shot_type", "shoot_style", "talent_gender", "setting",
        "lighting", "colour_mood", "text_overlay_type", "product_scale",
    )
    for fp in picked:
        d = _read_json(fp, {})
        if not isinstance(d, dict) or not d:
            continue
        row = {"asset": fp.stem}
        for k in tracked_keys:
            val = _clean_text(d.get(k) or "")
            if val and val.lower() not in ("none", "unknown", "na", "n/a"):
                counters.setdefault(k, Counter())[val] += 1
                row[k] = val
        if len(samples) < 8:
            samples.append(row)
    distributions = {
        k: [{"value": val, "count": cnt} for val, cnt in c.most_common(4)]
        for k, c in counters.items()
    }
    return {
        "total_files": total,
        "sampled": len(picked),
        "distributions": distributions,
        "samples": samples,
    }


def _read_playbook_summary(path: Path, max_lines: int = 18) -> dict:
    if not path.is_file():
        return {"present": False, "title": "", "bullets": [], "excerpt": ""}
    txt = _cur.words(brand_brain.strip_em_dashes(path.read_text(encoding="utf-8", errors="replace")))
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    title = ""
    bullets: list[str] = []
    for ln in lines:
        if ln.startswith("# ") and not title:
            title = ln[2:].strip()
        elif ln.startswith(("- ", "* ")):
            bullets.append(ln[2:].strip())
        elif ln.startswith("|") and "---" not in ln and not ln.lower().startswith("| visual") and not ln.lower().startswith("| length") and not ln.lower().startswith("| age"):
            cells = [c.strip() for c in ln.strip("|").split("|") if c.strip()]
            if cells:
                bullets.append(" | ".join(cells))
    return {
        "present": True,
        "title": title,
        "bullets": bullets[:max_lines],
        "excerpt": "\n".join(lines[:max_lines])[:1200],
    }


def _read_latest_site_snapshot(root: Path) -> dict:
    snap_dir = Path(root) / "outputs" / "landing_desk" / "site_snapshots"
    if not snap_dir.is_dir():
        return {"count": 0, "latest": None}
    files = sorted(
        [p for p in snap_dir.iterdir() if p.is_file() and p.suffix.lower() in {".json", ".html", ".htm", ".md", ".txt"}],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not files:
        return {"count": 0, "latest": None}
    latest = files[0]
    info: dict[str, Any] = {
        "file": latest.name,
        "updated_at": datetime.fromtimestamp(latest.stat().st_mtime).isoformat(timespec="seconds"),
        "title": "",
        "url": "",
        "offers": [],
        "trust_signals": [],
        "headlines": [],
        "excerpt": "",
    }
    if latest.suffix.lower() == ".json":
        d = _read_json(latest, {})
        if isinstance(d, dict):
            info["title"] = _clean_text(d.get("title") or d.get("page_title") or "")
            info["url"] = _clean_text(d.get("url") or d.get("source_url") or "")
            info["offers"] = [_clean_text(x) for x in (d.get("offers") or []) if _clean_text(x)][:8]
            info["trust_signals"] = [_clean_text(x) for x in (d.get("trust_signals") or []) if _clean_text(x)][:8]
            info["headlines"] = [_clean_text(x) for x in (d.get("headlines") or d.get("headings") or []) if _clean_text(x)][:8]
            body = _clean_text(d.get("text") or d.get("summary") or d.get("description") or "")
            info["excerpt"] = body[:600]
    else:
        raw = latest.read_text(encoding="utf-8", errors="replace")
        m_t = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
        if m_t:
            info["title"] = _clean_text(m_t.group(1))
        plain = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
        plain = re.sub(r"<[^>]+>", " ", plain)
        info["excerpt"] = _clean_text(plain)[:600]
    return {"count": len(files), "latest": info}


def _read_recursive_experiments(root: Path) -> tuple[list[dict], list[dict]]:
    p = Path(root) / "outputs" / "desk" / "recursive_experiments.json"
    data = _read_json(p, None)
    if data is None:
        return [], []
    winners: list[dict] = []
    losers: list[dict] = []

    def _norm_exp(it: Any) -> dict:
        if isinstance(it, dict):
            return _clean_obj({
                "id": str(it.get("id") or ""),
                "title": str(it.get("title") or it.get("name") or it.get("hypothesis") or "Experiment"),
                "angle": str(it.get("angle") or it.get("variant") or it.get("hypothesis") or ""),
                "verdict": str(it.get("verdict") or it.get("outcome") or it.get("status") or ""),
                "metric": str(it.get("metric") or ""),
                "lift": it.get("lift") if it.get("lift") is not None else it.get("delta"),
                "takeaway": str(it.get("takeaway") or it.get("learnings") or it.get("note") or ""),
            })
        return {"title": _clean_text(it), "verdict": "", "takeaway": ""}

    if isinstance(data, dict):
        for w in data.get("winners") or []:
            winners.append(_norm_exp(w))
        for l in data.get("losers") or []:
            losers.append(_norm_exp(l))
        rows = data.get("experiments") or data.get("items") or data.get("runs") or data.get("history") or data.get("results") or []
    elif isinstance(data, list):
        rows = data
    else:
        rows = []

    for r in rows:
        if not isinstance(r, dict):
            continue
        verdict = str(r.get("verdict") or r.get("outcome") or r.get("status") or "").strip().lower()
        won_flag = r.get("won") if "won" in r else r.get("winner")
        if verdict in ("won", "win", "winner", "worked", "passed", "promoted") or won_flag is True:
            winners.append(_norm_exp(r))
        elif verdict in ("lost", "lose", "loser", "didn't", "didnt", "failed", "rejected", "bleeder") or won_flag is False:
            losers.append(_norm_exp(r))
    return _clean_obj(winners[:20]), _clean_obj(losers[:20])


def _extract_banned_words(voice_donts: list[str], guardrails: list[str], bb_json: dict) -> tuple[list[str], list[str]]:
    creative = bb_json.get("creative") or {}
    banned_claims = [_clean_text(c) for c in (creative.get("banned_claims") or []) if _clean_text(c)]
    banned_words = [_clean_text(w) for w in (creative.get("banned_words") or []) if _clean_text(w)]

    for line in [*voice_donts, *guardrails]:
        ln = _clean_text(line)
        low = ln.lower()
        m_claim = re.search(r"(?:never\s+(?:claim|say)|banned\s+claim)\s*:\s*(.+)$", ln, re.I)
        if m_claim:
            val = m_claim.group(1).strip().strip(".")
            if val:
                banned_claims.append(val)
            continue
        m_avoid = re.search(r"(?:avoid|never use|banned words?)\s*:\s*(.+)$", ln, re.I)
        if m_avoid:
            for part in re.split(r"[,;/]", m_avoid.group(1)):
                tok = part.strip().strip(".\"'")
                if tok and 2 <= len(tok) <= 40 and "em dash" not in tok.lower():
                    banned_words.append(tok)
            continue
        if "never claim" in low and ":" not in low:
            after = re.split(r"never claim\s+", ln, maxsplit=1, flags=re.I)
            if len(after) == 2 and after[1].strip():
                banned_claims.append(after[1].strip().strip("."))

    return _dedupe_strs(banned_words, limit=30), _dedupe_strs(banned_claims, limit=30)


def _compute_avg_sentence_words(texts: list[str]) -> float:
    lengths: list[int] = []
    for txt in texts:
        clean = _clean_text(txt)
        if not clean:
            continue
        for sent in re.split(r"[.!?\n]+", clean):
            words = re.findall(r"[A-Za-z0-9']+", sent)
            if len(words) >= 2:
                lengths.append(len(words))
    if not lengths:
        return 12.0
    return round(sum(lengths) / len(lengths), 1)


def _product_priority_sort(items: list[dict], product_name: str | None, text_fn) -> list[dict]:
    if not product_name:
        return items
    ptoks = _tokens(product_name)
    if not ptoks:
        return items

    def score(it: dict) -> tuple[int, float]:
        blob = str(text_fn(it) or "").lower()
        hits = sum(1 for t in ptoks if t in blob)
        roas = float(it.get("roas") or 0)
        return (hits, roas)

    return sorted(items, key=score, reverse=True)


# ------------------------------------------------------------------ Public Packet Builder

def _packet_sources(root: Path) -> tuple[Path, ...]:
    """Every file and folder the packet reads (a folder counts each entry directly inside it)."""
    return (root / "brand_brain", root / "brand_brain" / ".claude", root / "brand_brain.json", root / "brand_theme.json",
            root / "playbooks", root / "warehouse.duckdb", root / "warehouse.duckdb.wal",
            root / "creative_library" / "tags_v2", root / "outputs" / "landing_desk" / "site_snapshots",
            root / "outputs" / "desk" / "recursive_experiments.json")


def build_grounding_packet(
    root: Path,
    *,
    product_name: str | None = None,
    avatar_name: str | None = None,
) -> dict:
    """Build a unified, bounded, zero-em-dash brand grounding packet from all local truth sources.

    The packet is reused while none of its sources has changed (brand_brain.files_signature); callers get a copy."""
    root = Path(root)
    key = ("brand_grounding.packet", str(root.absolute()), product_name or "", avatar_name or "")
    sig = brand_brain.files_signature(*_packet_sources(root))
    got = brand_brain.cache_get(key, sig)
    if got is not None:
        return got
    packet = _build_grounding_packet(root, product_name=product_name, avatar_name=avatar_name)
    brand_brain.cache_put(key, sig, packet)
    return packet


def _build_grounding_packet(root: Path, *, product_name: str | None, avatar_name: str | None) -> dict:
    ctx = brand_brain.compile_context(root, task_kind="general", max_chars=9000)
    bb_json = _read_json(root / "brand_brain.json", {})
    if not isinstance(bb_json, dict):
        bb_json = {}
    theme_json = _read_json(root / "brand_theme.json", {})
    if not isinstance(theme_json, dict):
        theme_json = {}

    pdir = root / "playbooks"
    ad_copy_repo = _read_json(pdir / "ad_copy_repo.json", {})
    repo_items = ad_copy_repo.get("items") if isinstance(ad_copy_repo, dict) else []
    if not isinstance(repo_items, list):
        repo_items = []
    repo_items = [x for x in repo_items if isinstance(x, dict)]

    duckdb_items = _read_duckdb_ad_copy(root, limit=24)
    ad_copy_md = _parse_ad_copy_md(pdir / "ad_copy.md")
    ad_copy_doc = _parse_ad_copy_doc(pdir / "ad_copy_doc.md")

    # Combine & rank historical ads (ROAS > 0, purchases > 0, spend)
    combined_ads = sorted(
        [*duckdb_items, *repo_items],
        key=lambda a: (
            1 if float(a.get("roas") or 0) >= 1.5 and float(a.get("purchases") or 0) >= 1 else 0,
            float(a.get("roas") or 0),
            float(a.get("spend") or 0),
        ),
        reverse=True,
    )
    if product_name:
        combined_ads = _product_priority_sort(
            combined_ads,
            product_name,
            lambda a: f"{a.get('ad_name', '')} {a.get('campaign_name', '')} {a.get('headline', '')} {a.get('primary_text', '')}",
        )

    # Creative intelligence
    creative_analysis = _read_json(pdir / "creative_analysis.json", {})
    if not isinstance(creative_analysis, dict):
        creative_analysis = {}
    tags_v2 = _sample_tags_v2(root, max_files=24)
    archetypes_info = _read_playbook_summary(pdir / "creative_archetypes.md")
    formats_info = _read_playbook_summary(pdir / "creative_formats.md")
    demographics_info = _read_playbook_summary(pdir / "demographics.md")

    # Storefront truth
    website_ctx = _read_json(pdir / "website_context.json", {})
    if not isinstance(website_ctx, dict):
        website_ctx = {}
    site_catalog = _read_json(pdir / "site_catalog.json", {})
    if not isinstance(site_catalog, dict):
        site_catalog = {}
    site_snapshot = _read_latest_site_snapshot(root)

    # Reference scripts (user uploaded)
    ref_scripts = list_reference_scripts(root)
    if product_name:
        ref_scripts = _product_priority_sort(
            ref_scripts,
            product_name,
            lambda s: f"{s.get('product', '')} {s.get('title', '')} {s.get('script_text', '')}",
        )

    # Recursive experiments winners/losers
    exp_winners, exp_losers = _read_recursive_experiments(root)

    # Extract winning headlines, hooks, bodies, CTAs
    win_ads_md = (ctx.get("winning_ads") or {}).get("ads") or []
    raw_headlines: list[str] = []
    raw_hooks: list[str] = []
    raw_bodies: list[str] = []
    raw_ctas: list[str] = []

    for ad in combined_ads:
        if ad.get("headline"):
            raw_headlines.append(str(ad["headline"]))
        pt = str(ad.get("primary_text") or "").strip()
        if pt:
            raw_hooks.append(_first_hook_line(pt))
            raw_bodies.append(pt[:600])
        if ad.get("cta"):
            raw_ctas.append(_normalize_cta(str(ad["cta"])))

    for wa in win_ads_md:
        if wa.get("hook"):
            raw_hooks.append(str(wa["hook"]))
            raw_headlines.append(str(wa["hook"]))
        if wa.get("why_worked"):
            raw_bodies.append(str(wa["why_worked"]))

    raw_headlines.extend(ad_copy_md["headlines"])
    raw_headlines.extend(ad_copy_doc["headlines"])
    raw_hooks.extend(ad_copy_md["hooks"])
    raw_hooks.extend(ad_copy_doc["hooks"])
    raw_bodies.extend(ad_copy_md["bodies"])
    raw_bodies.extend(ad_copy_doc["bodies"])
    raw_ctas.extend(ad_copy_doc["ctas"])

    for sc in ref_scripts:
        if sc.get("hook"):
            raw_hooks.append(sc["hook"])
        elif sc.get("script_text"):
            raw_hooks.append(_first_hook_line(sc["script_text"]))
        if sc.get("script_text"):
            raw_bodies.append(sc["script_text"][:600])
        if sc.get("cta"):
            raw_ctas.append(sc["cta"])

    if site_snapshot.get("latest"):
        raw_headlines.extend(site_snapshot["latest"].get("headlines") or [])
        if site_snapshot["latest"].get("title"):
            raw_headlines.append(site_snapshot["latest"]["title"])

    # Customer quotes, pain points, objections from avatars
    avatars = list(ctx.get("avatars") or [])
    if avatar_name:
        target_av = avatar_name.strip().lower()
        avatars = sorted(
            avatars,
            key=lambda a: (1 if target_av in str(a.get("name") or "").lower() else 0),
            reverse=True,
        )
    customer_quotes: list[dict] = []
    for av in avatars:
        av_name = _clean_text(av.get("name") or "Buyer")
        for hk in av.get("hooks") or []:
            raw_hooks.append(str(hk))
        for q in av.get("quotes") or []:
            customer_quotes.append({"avatar": av_name, "type": "quote", "text": _clean_text(q)})
        for pp in av.get("pain_points") or []:
            customer_quotes.append({"avatar": av_name, "type": "pain_point", "text": _clean_text(pp)})
        for obj in av.get("objections") or []:
            if isinstance(obj, dict) and obj.get("objection"):
                customer_quotes.append({
                    "avatar": av_name,
                    "type": "objection",
                    "text": _clean_text(obj["objection"]),
                    "rebuttal": _clean_text(obj.get("rebuttal") or ""),
                })

    winning_headlines = _dedupe_strs(raw_headlines, limit=20)
    winning_hooks = _dedupe_strs(raw_hooks, limit=24)
    winning_bodies = _dedupe_strs(raw_bodies, limit=18)
    real_cta_verbs = _dedupe_strs(raw_ctas, limit=16)

    # Visual identity
    colors = list(ctx.get("colors") or [])
    hexes: list[str] = []
    for c in colors:
        hx = str(c.get("hex") or "").strip().upper()
        if hx and hx not in hexes:
            hexes.append(hx)
    for k in ("accent", "deep", "ink", "page", "paper"):
        val = str(theme_json.get(k) or "").strip().upper()
        if val.startswith("#") and val not in hexes:
            hexes.append(val)
    typography = dict((brand_brain.parse_brand_guidelines(root)).get("typography") or {})
    if theme_json.get("heading_font") and not typography.get("Headings"):
        typography["Headings"] = str(theme_json["heading_font"])
    if theme_json.get("body_font") and not typography.get("Body"):
        typography["Body"] = str(theme_json["body_font"])

    style_rules = _dedupe_strs([
        *[f"Must include: {el.get('element')}" for el in ((creative_analysis.get("synthesis") or {}).get("must_include_elements") or []) if isinstance(el, dict) and el.get("element")],
        *[f"Avoid visual: {el.get('element')}" for el in ((creative_analysis.get("synthesis") or {}).get("avoid_elements") or []) if isinstance(el, dict) and el.get("element")],
        *archetypes_info.get("bullets", [])[:4],
    ], limit=12)

    visual_identity = {
        "colors": colors,
        "hexes": hexes,
        "theme": {k: theme_json.get(k) for k in ("accent", "deep", "ink", "page", "paper", "heading_font", "body_font") if theme_json.get(k)},
        "typography": typography,
        "style_rules": style_rules,
    }

    # Voice fingerprint
    voice = dict(ctx.get("voice") or {})
    creative_cfg = bb_json.get("creative") or {}
    dos = _dedupe_strs([*(voice.get("dos") or []), *(creative_cfg.get("must_use") or [])], limit=15)
    donts = _dedupe_strs([*(voice.get("donts") or []), *(ctx.get("guardrails") or [])], limit=15)
    banned_words, banned_claims = _extract_banned_words(voice.get("donts") or [], ctx.get("guardrails") or [], bb_json)
    corpus_for_cadence = [
        *winning_bodies[:12],
        *[s.get("script_text", "") for s in ref_scripts[:8]],
        *(ctx.get("key_phrases") or []),
    ]
    avg_sentence_words = _compute_avg_sentence_words(corpus_for_cadence)
    tone_markers = _dedupe_strs([
        *[p.strip() for p in re.split(r"[,;/]", str(voice.get("personality") or "")) if p.strip()],
        *[str(av.get("tone") or "") for av in avatars[:3]],
        *(ctx.get("key_phrases") or [])[:6],
    ], limit=12)

    voice_fingerprint = {
        "personality": _clean_text(voice.get("personality") or creative_cfg.get("voice") or ""),
        "writes_like": _clean_text(voice.get("writes_like") or ""),
        "dos": dos,
        "donts": donts,
        "banned_words": banned_words,
        "banned_claims": banned_claims,
        "avg_sentence_words": avg_sentence_words,
        "tone_markers": tone_markers,
    }

    # Storefront summary
    cat_pages = site_catalog.get("pages") if isinstance(site_catalog.get("pages"), list) else []
    if product_name and cat_pages:
        cat_pages = _product_priority_sort(
            [p for p in cat_pages if isinstance(p, dict)],
            product_name,
            lambda p: f"{p.get('title', '')} {p.get('url', '')}",
        )
    storefront = {
        "url": _clean_text(website_ctx.get("url") or ctx.get("store_url") or ""),
        "title": _clean_text(website_ctx.get("title") or ""),
        "description": _clean_text(website_ctx.get("description") or ""),
        "offers": _dedupe_strs(website_ctx.get("offers") or [], limit=8),
        "trust_signals": _dedupe_strs(website_ctx.get("trust_signals") or [], limit=8),
        "categories": _dedupe_strs(website_ctx.get("categories") or [], limit=16),
        "catalog_pages_total": int(site_catalog.get("total") or len(cat_pages) or 0),
        "sample_pages": [
            {"title": _clean_text(p.get("title")), "url": _clean_text(p.get("url"))}
            for p in cat_pages[:10] if isinstance(p, dict)
        ],
        "site_snapshot": site_snapshot.get("latest"),
    }

    # Coverage metrics
    files_meta = brand_brain.list_files(root)
    canon_present = sum(1 for f in files_meta if f.get("kind") == "canonical" and f.get("status") == "present")
    ad_copy_samples_count = len(repo_items) + len(duckdb_items) + len(ad_copy_md["bodies"]) + len(ad_copy_doc["bodies"])
    creative_tags_count = int(tags_v2.get("total_files") or 0)
    ref_scripts_count = len(ref_scripts)
    site_snapshot_count = int(site_snapshot.get("count") or 0) or (
        1 if (website_ctx.get("url") or website_ctx.get("offers") or site_catalog.get("pages")) else 0
    )
    meta_winners_count = len(win_ads_md) + sum(
        1 for a in combined_ads if float(a.get("roas") or 0) >= 1.5 and float(a.get("purchases") or 0) >= 1
    )
    exp_winners_count = len(exp_winners)

    readiness_pts = (
        round(30 * min(canon_present, 9) / 9)
        + (20 if ad_copy_samples_count >= 10 else (12 if ad_copy_samples_count >= 3 else (6 if ad_copy_samples_count >= 1 else 0)))
        + (10 if creative_tags_count >= 5 else (6 if creative_tags_count >= 1 else 0))
        + (10 if ref_scripts_count >= 2 else (6 if ref_scripts_count == 1 else 0))
        + (10 if site_snapshot_count >= 1 else 0)
        + (15 if meta_winners_count >= 3 else (10 if meta_winners_count >= 1 else 0))
        + (5 if exp_winners_count >= 1 else 0)
    )
    coverage = {
        "brand_brain_files": canon_present,
        "ad_copy_samples": ad_copy_samples_count,
        "creative_tags": creative_tags_count,
        "reference_scripts": ref_scripts_count,
        "site_snapshot": site_snapshot_count,
        "meta_winners": meta_winners_count,
        "experiment_winners": exp_winners_count,
        "grounding_readiness_pct": max(0, min(100, int(readiness_pts))),
    }

    return _clean_obj({
        "brand_name": ctx.get("brand_name") or root.name,
        "store_url": ctx.get("store_url") or storefront["url"],
        "brain_hash": ctx.get("brain_hash") or "",
        "product_name": _clean_text(product_name or ""),
        "avatar_name": _clean_text(avatar_name or ""),
        "prompt_context": ctx.get("prompt_context") or "",
        "diagnosis": ctx.get("diagnosis") or {},
        "products": ctx.get("products") or {},
        "avatars": avatars,
        "usps": ctx.get("usps") or [],
        "key_phrases": ctx.get("key_phrases") or [],
        "guardrails": ctx.get("guardrails") or [],
        "competitors": ctx.get("competitors") or {},
        "winning_headlines": winning_headlines,
        "winning_hooks": winning_hooks,
        "winning_bodies": winning_bodies,
        "real_cta_verbs": real_cta_verbs,
        "customer_quotes": customer_quotes[:24],
        "reference_scripts": ref_scripts,
        "visual_identity": visual_identity,
        "voice_fingerprint": voice_fingerprint,
        "creative_intelligence": {
            "stats": creative_analysis.get("stats") or {},
            "synthesis": creative_analysis.get("synthesis") or {},
            "tags_v2": tags_v2,
            "archetypes": archetypes_info,
            "formats": formats_info,
            "demographics": demographics_info,
        },
        "storefront": storefront,
        "experiment_winners": exp_winners,
        "experiment_losers": exp_losers,
        "coverage": coverage,
    })


# ------------------------------------------------------------------ Copy Blacklist Linter & Cleaner

def _split_copy_units(text: str) -> list[dict]:
    """Split text into sentence/line units preserving position and sentence metadata."""
    units: list[dict] = []
    for raw_line in str(text or "").splitlines():
        ln = raw_line.strip()
        if not ln:
            continue
        # Skip markdown horizontal rules, table borders, and bare headings
        if re.fullmatch(r"[-*_]{3,}", ln) or re.fullmatch(r"\|[\s:\-|]+\|", ln):
            continue
        # Strip leading markdown list marker for analysis
        cleaned_ln = re.sub(r"^(?:[-*•]|\d+\.)\s+", "", ln).strip()
        if not cleaned_ln:
            continue
        # Split into sentences inside line
        parts = re.split(r"(?<=[.!?])\s+", cleaned_ln)
        for p in parts:
            s = p.strip()
            if not s:
                continue
            words = re.findall(r"[A-Za-z0-9']+", s)
            if not words:
                continue
            units.append({
                "text": s,
                "words": words,
                "lower_words": [w.lower() for w in words],
                "is_question": s.endswith("?"),
                "is_heading": ln.startswith("#"),
            })
    return units


def _collect_grounding_phrases(grounding: dict | None) -> list[str]:
    if not isinstance(grounding, dict):
        return []
    candidates: list[str] = []
    if grounding.get("brand_name"):
        candidates.append(str(grounding["brand_name"]))
    prods = grounding.get("products") or {}
    if isinstance(prods, dict):
        if prods.get("hero_product"):
            candidates.append(str(prods["hero_product"]))
        for item in prods.get("catalog") or []:
            if isinstance(item, dict) and item.get("name"):
                candidates.append(str(item["name"]))
    candidates.extend(str(x) for x in (grounding.get("key_phrases") or []))
    candidates.extend(str(x) for x in (grounding.get("winning_headlines") or [])[:10])
    candidates.extend(str(x) for x in (grounding.get("winning_hooks") or [])[:10])
    candidates.extend(str(x) for x in (grounding.get("real_cta_verbs") or [])[:8])
    for q in (grounding.get("customer_quotes") or [])[:10]:
        if isinstance(q, dict) and q.get("text"):
            candidates.append(str(q["text"]))
        elif isinstance(q, str):
            candidates.append(q)
    return _dedupe_strs(candidates, limit=50)


def lint_copy_quality(text: str, grounding: dict | None = None) -> dict:
    """Enforce ai-copy-blacklist.md + Brand Brain guardrails deterministically."""
    raw = str(text or "").replace("\r\n", "\n")
    violations: list[dict] = []

    def _add(rule: str, severity: str, match: str, fix_hint: str) -> None:
        violations.append({
            "rule": rule,
            "severity": severity,
            "match": _clean_text(str(match or "").replace(EM_DASH, "[U+2014]"))[:140],
            "fix_hint": _clean_text(fix_hint),
        })

    # 1. Em dashes (\u2014 or double-hyphen -- used as em dash)
    em_warnings = brand_brain.lint_em_dashes(raw)
    for w in em_warnings:
        _add(
            "em_dash",
            "error",
            f"U+2014 near '{w['snippet'].replace(EM_DASH, '[U+2014]')}'",
            "Replace em dashes with commas, periods, or single hyphens.",
        )
    for ln in raw.splitlines():
        if re.match(r"^\s*(?:-{3,}|\|[\s:\-|]+\|)\s*$", ln):
            continue
        for m in re.finditer(r"(?<!-)--(?!-)", ln):
            lo = max(0, m.start() - 16)
            hi = min(len(ln), m.end() + 16)
            _add(
                "em_dash",
                "error",
                ln[lo:hi],
                "Replace '--' dash crutch with a comma, colon, or single hyphen.",
            )

    # 2. False Contrast Stack ("It's not X. It's not Y. It's Z." / "Not X. Not Y. Just Z.")
    fc_pat = re.compile(
        r"(?is)\b(?:(?:it'?s|it\s+is|this\s+is|that'?s)\s+not|not(?:\s+just|\s+about)?|(?:it|this|that)\s+isn'?t)\s+"
        r"[^.!?\n]{1,90}[.!?\n]+\s*"
        r"(?:(?:it'?s|it\s+is|this\s+is|that'?s)\s+not|not(?:\s+just|\s+about)?|(?:it|this|that)\s+isn'?t)\s+"
        r"[^.!?\n]{1,90}[.!?\n]+\s*"
        r"(?:(?:it'?s|it\s+is|this\s+is|that'?s|just|simply|instead)\b[^.!?\n]{1,90}[.!?]?)"
    )
    for m in fc_pat.finditer(raw):
        _add(
            "false_contrast_stack",
            "error",
            m.group(0),
            "Rewrite using a direct comparison or reverse-engineer narrative instead of 'Not X. Not Y. It's Z.'",
        )

    # 3 & 4. Sentence/line structural patterns
    units = _split_copy_units(raw)

    # 3. Parallel Repetition Stack (2+ consecutive sentences/lines sharing 1-2 word opener frame)
    i = 0
    while i < len(units) - 1:
        u1 = units[i]
        u2 = units[i + 1]
        if u1["is_heading"] or u2["is_heading"]:
            i += 1
            continue
        lw1 = u1["lower_words"]
        lw2 = u2["lower_words"]
        # Check 2-word opener match first
        if len(lw1) >= 2 and len(lw2) >= 2 and (lw1[0], lw1[1]) == (lw2[0], lw2[1]):
            pair = (lw1[0], lw1[1])
            short_or_stack = (len(lw1) <= 10 and len(lw2) <= 10) or pair not in _COMMON_2WORD_NON_STACK
            if short_or_stack:
                j = i + 2
                while j < len(units) and len(units[j]["lower_words"]) >= 2 and tuple(units[j]["lower_words"][:2]) == pair:
                    j += 1
                snippet = " / ".join(u["text"] for u in units[i:j])
                _add(
                    "parallel_repetition_stack",
                    "error",
                    snippet,
                    "Rewrite using the Escalation Principle so each line adds new information instead of repeating the opener.",
                )
                i = j
                continue

        # Check 1-word opener match
        w1 = lw1[0]
        if w1 == lw2[0]:
            j = i + 2
            while j < len(units) and units[j]["lower_words"][0] == w1:
                j += 1
            run_len = j - i
            is_trigger = w1 in _PARALLEL_TRIGGER_OPENERS
            is_short_echo = all(len(u["lower_words"]) <= 6 for u in units[i:j]) and w1 not in _COMMON_NON_STACK_OPENERS
            if is_trigger or is_short_echo or (run_len >= 3 and w1 not in _COMMON_NON_STACK_OPENERS):
                snippet = " / ".join(u["text"] for u in units[i:j])
                _add(
                    "parallel_repetition_stack",
                    "error",
                    snippet,
                    f"Vary sentence openings instead of repeating '{w1}' across consecutive lines.",
                )
                i = j
                continue
        i += 1

    # 4. Triple Short Sentence Stack (3+ consecutive declarative <=5 word sentences)
    k = 0
    while k < len(units):
        if units[k]["is_heading"] or units[k]["is_question"] or len(units[k]["words"]) > 5:
            k += 1
            continue
        m_end = k + 1
        while (
            m_end < len(units)
            and not units[m_end]["is_heading"]
            and not units[m_end]["is_question"]
            and len(units[m_end]["words"]) <= 5
        ):
            m_end += 1
        if m_end - k >= 3:
            snippet = " ".join(u["text"] for u in units[k:m_end])
            _add(
                "triple_short_sentence_stack",
                "error",
                snippet,
                "Vary sentence rhythm by combining or expanding staccato <=5 word sentences.",
            )
            k = m_end
        else:
            k += 1

    # 5. Rhetorical Section Openers
    for pat, hint in _RHETORICAL_OPENER_PATTERNS:
        for m in re.finditer(pat, raw):
            _add("rhetorical_section_opener", "error", m.group(0).strip(), hint)

    # 6. "Imagine..." generic opener
    imagine_seen: set[tuple[int, int]] = set()
    for pat in (
        r"(?im)(?:^|[.!?]\s+|\n)imagine\b[^.!?\n]{0,80}",
        r"(?i)\bimagine\s+waking\s+up\b[^.!?\n]{0,60}",
    ):
        for m in re.finditer(pat, raw):
            span = (m.start(), m.end())
            if any(abs(span[0] - s[0]) < 8 for s in imagine_seen):
                continue
            imagine_seen.add(span)
            _add(
                "imagine_opener",
                "error",
                m.group(0).strip(),
                "Start with a hard fact, real customer quote, or concrete number instead of 'Imagine...'.",
            )

    # 7. Banned filler & AI slop cliches
    for pat, label, hint in _SLOP_CLICHE_PATTERNS:
        for m in re.finditer(pat, raw, flags=re.I):
            _add("ai_slop_cliche", "error", m.group(0) or label, hint)

    # 8. Over-hedging & emoji/exclamation overload
    for pat, hint in _HEDGING_PATTERNS:
        for m in re.finditer(pat, raw, flags=re.I):
            _add("over_hedging", "error", m.group(0), hint)

    emojis = _EMOJI_RE.findall(raw)
    if len(emojis) >= 3:
        _add(
            "emoji_overload",
            "error",
            f"{len(emojis)} emojis ({''.join(emojis[:6])})",
            "Remove decorative emojis from copy; keep copy clean unless explicitly formatting a social ad.",
        )

    excl_count = raw.count("!")
    if "!!" in raw or excl_count >= 3:
        _add(
            "exclamation_overload",
            "error",
            f"{excl_count} exclamation points",
            "Limit exclamation points; convey urgency through proof and the offer, not punctuation.",
        )

    # 9. Brand Brain banned_words & banned_claims
    vf = (grounding or {}).get("voice_fingerprint") if isinstance(grounding, dict) else {}
    if isinstance(vf, dict):
        for bw in vf.get("banned_words") or []:
            tok = str(bw or "").strip()
            if not tok:
                continue
            m = re.search(rf"(?i)\b{re.escape(tok)}\b", raw)
            if m:
                _add(
                    "brand_banned_word",
                    "error",
                    m.group(0),
                    f"Remove brand-banned term '{tok}' per Brand Brain voice guardrails.",
                )
        for bc in vf.get("banned_claims") or []:
            claim = str(bc or "").strip()
            if not claim:
                continue
            m = re.search(re.escape(claim), raw, flags=re.I)
            if m:
                _add(
                    "brand_banned_claim",
                    "error",
                    m.group(0),
                    f"Remove unsupported or banned brand claim '{claim}'.",
                )

    # Grounding hits check
    grounding_hits: list[str] = []
    raw_low = raw.lower()
    raw_toks = set(_tokens(raw))
    for phrase in _collect_grounding_phrases(grounding):
        pl = phrase.lower().strip()
        if not pl:
            continue
        if len(pl) >= 4 and pl in raw_low:
            grounding_hits.append(phrase)
            continue
        ptoks = _tokens(pl)
        if len(ptoks) >= 2 and sum(1 for t in ptoks if t in raw_toks) >= min(len(ptoks), 2):
            grounding_hits.append(phrase)
    grounding_hits = _dedupe_strs(grounding_hits, limit=12)

    # Deterministic score calculation
    penalty = 0
    for v in violations:
        penalty += 18 if v["severity"] == "error" else 8
    score = max(0, min(100, 100 - penalty))
    passed = (len(violations) == 0) and score >= 85

    if passed:
        suggestion = (
            "Copy passes all AI copy blacklist and Brand Brain checks."
            + (f" Grounded with {len(grounding_hits)} brand proof hit(s)." if grounding_hits else "")
        )
    else:
        top_rules = _dedupe_strs([v["rule"].replace("_", " ") for v in violations], limit=4)
        suggestion = f"Fix {len(violations)} issue(s) ({', '.join(top_rules)}) before publishing."

    return _clean_obj({
        "score": score,
        "passed": passed,
        "violations": violations,
        "grounding_hits": grounding_hits,
        "suggestion": suggestion,
    })


def clean_slop_copy(text: str, grounding: dict | None = None) -> tuple[str, dict]:
    """Rewrite fixable AI slop cleanly, strip em dashes, and re-run lint_copy_quality."""
    s = brand_brain.strip_em_dashes(str(text or "")).replace("\r\n", "\n")
    # Replace '--' em-dash crutches outside markdown rules/tables
    fixed_lines: list[str] = []
    for ln in s.splitlines():
        if re.match(r"^\s*(?:-{3,}|\|[\s:\-|]+\|)\s*$", ln):
            fixed_lines.append(ln)
        else:
            ln = re.sub(r"[ \t]*(?<!-)--(?!-)[ \t]*", " - ", ln)
            fixed_lines.append(ln)
    s = "\n".join(fixed_lines)

    # 1. Strip banned filler openers & rhetorical section openers
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))let'?s dive (?:right )?(?:in|into)[.!:]*[ \t]*", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))here'?s the thing[:,.\s]+", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))at the end of the day[,.\s]+", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))in today'?s (?:fast[- ]paced|digital|modern|busy)\s+(?:world|landscape|era)[,.\s]+", "", s)
    s = re.sub(r"(?im)\bmore on that later[.!]*", "", s)
    s = re.sub(r"(?im)\bbut wait,?\s+there'?s more[.!]*", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))but what does that (?:actually|really) mean\?[ \t]*", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))so,?\s+how does (?:it|this|that) (?:actually )?work\?[ \t]*", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))here'?s the (?:truth|reality|secret|catch|kicker|deal|reason)\s*[:.]\s*", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))want to know (?:why|how|the secret)\?[ \t]*", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))what if (?:i|we) told you[ \t]+", "", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))why does (?:this|that|it) matter\?[ \t]*", "", s)

    # 2. Rewrite "Imagine..." generic opener cleanly
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))imagine waking up to[ \t]+", "Start every day with ", s)
    s = re.sub(r"(?im)\bimagine waking up[ \t]+", "wake up ", s)
    s = re.sub(r"(?im)(?:^|(?<=[.!?]\s)|(?<=\n))imagine[ \t]+", "Picture ", s)
    s = re.sub(r"(?im)^([a-z])", lambda m: m.group(1).upper(), s)

    # 3. Replace AI slop buzzwords
    buzz_replacements = (
        (r"\bgame[- ]changer\b", "proven upgrade"),
        (r"\belevate your\b", "upgrade your"),
        (r"\bunleash\b", "bring out"),
        (r"\brevolutionary\b", "purpose-built"),
        (r"\bunlock the secrets?\b", "see the mechanics"),
        (r"\bseamlessly\b", "cleanly"),
        (r"\bdelve into\b", "look at"),
        (r"\bdelve\b", "look"),
        (r"\btapestry\b", "mix"),
        (r"\btestament\b", "proof"),
    )
    for pat, repl in buzz_replacements:
        s = re.sub(pat, repl, s, flags=re.I)

    # 4. Replace weak hedging
    s = re.sub(r"\bcould potentially\b", "can", s, flags=re.I)
    s = re.sub(r"\bin many cases,?\s*", "", s, flags=re.I)
    s = re.sub(r"\bmight help\b", "helps", s, flags=re.I)
    s = re.sub(r"\bmight be\b", "is", s, flags=re.I)
    s = re.sub(r"\bmight\b", "can", s, flags=re.I)
    s = re.sub(r"\boften,?\s*", "", s, flags=re.I)
    s = re.sub(r"\busually,?\s*", "", s, flags=re.I)

    # 5. Strip excessive emojis (>=3 -> remove) and exclamation overload
    if len(_EMOJI_RE.findall(s)) >= 3:
        s = _EMOJI_RE.sub("", s)
    s = re.sub(r"!{2,}", ".", s)
    if s.count("!") >= 3:
        parts = s.split("!")
        s = ".".join(parts[:-1]) + "." + parts[-1]

    # 6. Collapse False Contrast Stack ("It's not X. It's not Y. It's Z.")
    fc_pat = re.compile(
        r"(?is)\b(?:(?:it'?s|it\s+is|this\s+is|that'?s)\s+not|not(?:\s+just|\s+about)?|(?:it|this|that)\s+isn'?t)\s+"
        r"([^.!?\n]{1,90})[.!?\n]+\s*"
        r"(?:(?:it'?s|it\s+is|this\s+is|that'?s)\s+not|not(?:\s+just|\s+about)?|(?:it|this|that)\s+isn'?t)\s+"
        r"([^.!?\n]{1,90})[.!?\n]+\s*"
        r"((?:it'?s|it\s+is|this\s+is|that'?s|just|simply|instead)\b[^.!?\n]{1,90}[.!?]?)"
    )

    def _fix_fc(m: re.Match) -> str:
        x = m.group(1).strip().rstrip(".")
        y = m.group(2).strip().rstrip(".")
        z = re.sub(r"^(?:it'?s|it\s+is|this\s+is|that'?s|just|simply|instead)\s+", "", m.group(3).strip(), flags=re.I)
        return f"Skip {x} and {y}: focus on {z}"

    s = fc_pat.sub(_fix_fc, s)

    # 7. Deduplicate consecutive parallel opener echoes & triple short sentence stacks per paragraph block
    def _clean_sentence_seq(sents: list[str]) -> list[str]:
        merged: list[str] = []
        idx = 0
        while idx < len(sents):
            w_cur = re.findall(r"[A-Za-z0-9']+", sents[idx])
            if idx + 1 < len(sents) and w_cur:
                w_nxt = re.findall(r"[A-Za-z0-9']+", sents[idx + 1])
                lw_cur = [w.lower() for w in w_cur]
                lw_nxt = [w.lower() for w in w_nxt]
                same_two = len(lw_cur) >= 2 and len(lw_nxt) >= 2 and lw_cur[:2] == lw_nxt[:2] and (
                    (len(lw_cur) <= 10 and len(lw_nxt) <= 10) or tuple(lw_cur[:2]) not in _COMMON_2WORD_NON_STACK
                )
                same_one = bool(lw_cur and lw_nxt and lw_cur[0] == lw_nxt[0] and (
                    lw_cur[0] in _PARALLEL_TRIGGER_OPENERS
                    or (len(lw_cur) <= 6 and len(lw_nxt) <= 6 and lw_cur[0] not in _COMMON_NON_STACK_OPENERS)
                ))
                if same_two or same_one:
                    prefix_len = 2 if same_two else 1
                    run = [sents[idx]]
                    j = idx + 1
                    while j < len(sents):
                        wj = [w.lower() for w in re.findall(r"[A-Za-z0-9']+", sents[j])]
                        if len(wj) >= prefix_len and wj[:prefix_len] == lw_cur[:prefix_len]:
                            run.append(sents[j])
                            j += 1
                        else:
                            break
                    tails: list[str] = [run[0].rstrip(".!?")]
                    pat_drop = re.compile(
                        r"^\s*" + r"\s+".join(re.escape(w) for w in lw_cur[:prefix_len]) + r"\b[:,]?\s*",
                        flags=re.I,
                    )
                    for item in run[1:]:
                        tail = pat_drop.sub("", item).strip().rstrip(".!?")
                        if tail:
                            tails.append(tail)
                    combined = ", ".join(tails[:-1]) + " and " + tails[-1] + "." if len(tails) >= 2 else run[0]
                    merged.append(combined)
                    idx = j
                    continue
            merged.append(sents[idx])
            idx += 1

        final_sents: list[str] = []
        k = 0
        while k < len(merged):
            wc = len(re.findall(r"[A-Za-z0-9']+", merged[k]))
            if wc <= 5 and not merged[k].endswith("?"):
                m_end = k + 1
                while (
                    m_end < len(merged)
                    and len(re.findall(r"[A-Za-z0-9']+", merged[m_end])) <= 5
                    and not merged[m_end].endswith("?")
                ):
                    m_end += 1
                if m_end - k >= 3:
                    group = [g.rstrip(".") for g in merged[k:m_end]]
                    rest = [g[0].lower() + g[1:] if len(g) > 1 and not g.startswith("I ") else g for g in group[1:]]
                    joined = group[0] + ", " + ", ".join(rest[:-1] + ["and " + rest[-1]] if len(rest) > 1 else rest) + "."
                    final_sents.append(joined)
                    k = m_end
                    continue
            final_sents.append(merged[k])
            k += 1
        return final_sents

    cleaned_blocks: list[str] = []
    for block in re.split(r"\n\s*\n", s.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        if all(ln.startswith("#") or re.fullmatch(r"[-*_]{3,}", ln) or ln.startswith("|") for ln in lines):
            cleaned_blocks.append("\n".join(lines))
            continue
        # Extract sentence sequence across non-bullet lines in the paragraph
        sents: list[str] = []
        for ln in lines:
            if ln.startswith(("#", "|")) or re.fullmatch(r"[-*_]{3,}", ln):
                sents.append(ln)
            else:
                ln_clean = re.sub(r"^(?:[-*•]|\d+\.)\s+", "", ln)
                sents.extend(x.strip() for x in re.split(r"(?<=[.!?])\s+", ln_clean) if x.strip())
        seq = _clean_sentence_seq(sents)
        line_out = " ".join(seq)
        line_out = re.sub(r"\s+([.,!?;:])", r"\1", line_out)
        line_out = re.sub(r"\.{2,}", ".", line_out)
        line_out = re.sub(r"[ \t]{2,}", " ", line_out).strip()
        if line_out:
            line_out = line_out[0].upper() + line_out[1:]
        cleaned_blocks.append(line_out)

    cleaned = brand_brain.strip_em_dashes("\n\n".join(cleaned_blocks).strip())
    report = lint_copy_quality(cleaned, grounding=grounding)
    return cleaned, report
