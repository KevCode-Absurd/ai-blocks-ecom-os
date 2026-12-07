"""Central Living Brand Brain engine (PRD-01).

Manages the canonical 9-file Brand Brain inside `<brand>/brand_brain/`:
  1. README.md                    Index and usage guide
  2. brand-guidelines.md          Story, voice & tone, visual identity, USPs, guardrails
  3. products-and-positioning.md  Pricing summary, product catalog, best sellers, offers
  4. customer-avatars.md          Ranked buyer personas with verbatim review grounding
  5. competitors.md               Competitive landscape, differentiation, whitespace gaps
  6. brain.md                     Living intelligence: Brand Diagnosis, decisions, learnings
  7. recent-changes.md            Chronological freshness log (newest at top)
  8. winning-ads.md               Proven ad formats, hooks, visuals, ROAS/spend stats
  9. .claude/CLAUDE.md            Auto-context and session update rules
  +  assets/<Product Name>/       Product gallery images indexed per SKU/product

All generated and edited outputs enforce zero em dashes (\\u2014).
"""

from __future__ import annotations

import copy
import csv
import functools
import hashlib
import html as _html
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

EM_DASH = "\u2014"

CANONICAL_FILES: tuple[str, ...] = (
    "README.md",
    "brand-guidelines.md",
    "products-and-positioning.md",
    "customer-avatars.md",
    "competitors.md",
    "brain.md",
    "recent-changes.md",
    "winning-ads.md",
    ".claude/CLAUDE.md",
)

CANONICAL_META: dict[str, dict[str, str]] = {
    "README.md": {
        "title": "README",
        "description": "Index, file directory, and usage guide",
        "priority": "entry",
    },
    "brand-guidelines.md": {
        "title": "Brand Guidelines",
        "description": "Story, voice and tone, colors, typography, USPs, guardrails",
        "priority": "always",
    },
    "products-and-positioning.md": {
        "title": "Products & Positioning",
        "description": "Pricing summary, catalog, best sellers, offers",
        "priority": "product",
    },
    "customer-avatars.md": {
        "title": "Customer Avatars",
        "description": "Ranked buyer personas grounded in customer reviews",
        "priority": "audience",
    },
    "competitors.md": {
        "title": "Competitors",
        "description": "Competitive landscape, differentiation, whitespace gaps",
        "priority": "strategy",
    },
    "brain.md": {
        "title": "Living Brain",
        "description": "Brand Diagnosis, key decisions, what works, what to avoid, open questions",
        "priority": "first",
    },
    "recent-changes.md": {
        "title": "Recent Changes",
        "description": "Chronological freshness log (read first by every agent)",
        "priority": "first",
    },
    "winning-ads.md": {
        "title": "Winning Ads",
        "description": "Proven ad formats, hooks, visuals, ROAS and spend takeaways",
        "priority": "creative",
    },
    ".claude/CLAUDE.md": {
        "title": "Agent Instructions",
        "description": "Auto-context and session update protocol for AI assistants",
        "priority": "system",
    },
}

LEGACY_FILE_RE = re.compile(r"^\d+[A-Za-z0-9_-]*\.md$")
ASSET_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif", ".bmp", ".mp4", ".mov"}
SKIP_PRODUCT_SUBSTRINGS = ("shipping protection", "free returns", "warranty", "gift card", "route ", "re:do")

_BRAIN_SECTION_ALIASES: dict[str, str] = {
    "key decisions": "Key Decisions",
    "decisions": "Key Decisions",
    "key_decisions": "Key Decisions",
    "what we know works": "What We Know Works",
    "what works": "What We Know Works",
    "works": "What We Know Works",
    "what_works": "What We Know Works",
    "what_we_know_works": "What We Know Works",
    "open questions": "Open Questions",
    "questions": "Open Questions",
    "open_questions": "Open Questions",
    "ideas to explore": "Ideas to Explore",
    "ideas": "Ideas to Explore",
    "ideas_to_explore": "Ideas to Explore",
    "what to avoid": "What to Avoid",
    "avoid": "What to Avoid",
    "what_to_avoid": "What to Avoid",
    "product notes": "Product Notes",
    "product_notes": "Product Notes",
}


# ------------------------------------------------------------------ Read cache (one parse per file version)

# A console request reads the same Brand Brain files many times (compile_context, then each desk's own parse_* calls).
# Results are kept per brand folder and reused while every file they read keeps its modified time and size. Files
# changed in the last few seconds are never trusted (a quick second edit of the same length can keep the same
# modified time), and callers always get their own copy, so nothing they change leaks into the cache.
_CACHE_LOCK = threading.Lock()
_CACHE: dict[tuple, tuple[tuple, object]] = {}
_CACHE_MAX = 512
_RACY_NS = 3_000_000_000


def files_signature(*paths: Path) -> tuple | None:
    """(modified time, size) of each path; a folder adds every entry directly inside it. None while any of them
    changed in the last few seconds (too fresh to trust a cached result)."""
    out: list = []
    fresh = time.time_ns() - _RACY_NS
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            out.append(None)
            continue
        if st.st_mtime_ns > fresh:
            return None
        out.append((st.st_mtime_ns, st.st_size))
        if os.path.isdir(p):
            try:
                with os.scandir(p) as it:
                    ents = sorted(it, key=lambda e: e.name)
                for e in ents:
                    est = e.stat()
                    if est.st_mtime_ns > fresh:
                        return None
                    out.append((e.name, est.st_mtime_ns, est.st_size))
            except OSError:
                out.append("unreadable")
    return tuple(out)


def cache_get(key: tuple, sig: tuple | None):
    """A copy of the cached value for key when it was stored with the same signature, else None."""
    if sig is None:
        return None
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is None or hit[0] != sig:
        return None
    return copy.deepcopy(hit[1])


def cache_put(key: tuple, sig: tuple | None, value) -> None:
    if sig is None:
        return
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = (sig, copy.deepcopy(value))


def _brain_sig(root: Path) -> tuple | None:
    bb = _bb_dir(root)
    return files_signature(*(bb / n for n in CANONICAL_FILES), Path(root) / "brand_brain.json",
                           Path(root) / "brand_theme.json")


def _cached_parse(fn):
    """Reuse a parse of the Brand Brain while its files are unchanged (see the read cache note above)."""
    @functools.wraps(fn)
    def wrapper(root, *args, **kwargs):
        key = ("brand_brain." + fn.__name__, os.path.abspath(str(root)), args, tuple(sorted(kwargs.items())))
        sig = _brain_sig(Path(root))
        got = cache_get(key, sig)
        if got is not None:
            return got
        val = fn(root, *args, **kwargs)
        cache_put(key, sig, val)
        return val
    return wrapper


# ------------------------------------------------------------------ Em-dash linting & stripping

def strip_em_dashes(text: str) -> str:
    """Remove every \\u2014 em dash cleanly, replacing with '-' or ', ' / ' - '."""
    s = str(text or "")
    if EM_DASH not in s:
        return s
    s = re.sub(r"(?<=\|)[ \t]*\u2014[ \t]*(?=\|)", " - ", s)
    s = re.sub(r"^[ \t]*\u2014[ \t]*", "- ", s, flags=re.M)
    s = re.sub(r"(?<=\S)[ \t]*\u2014[ \t]*(?=\S)", " - ", s)
    s = re.sub(r"[ \t]*\u2014[ \t]*", " - ", s)
    return s.replace(EM_DASH, "-")


def lint_em_dashes(text: str) -> list[dict]:
    """Return 1-indexed line/col warnings for every \\u2014 occurrence."""
    warnings: list[dict] = []
    for line_no, line in enumerate(str(text or "").splitlines(), start=1):
        pos = 0
        while True:
            idx = line.find(EM_DASH, pos)
            if idx < 0:
                break
            lo = max(0, idx - 24)
            hi = min(len(line), idx + 25)
            warnings.append({
                "line": line_no,
                "col": idx + 1,
                "snippet": line[lo:hi],
                "message": f"Em dash (\\u2014) found at line {line_no}, column {idx + 1}",
            })
            pos = idx + 1
    return warnings


# ------------------------------------------------------------------ Structure & safe I/O

def _bb_dir(root: Path) -> Path:
    return Path(root) / "brand_brain"


def _assets_dir(root: Path) -> Path:
    return _bb_dir(root) / "assets"


def ensure_structure(root: Path) -> Path:
    """Create brand_brain/, .claude/, and assets/ dirs without overwriting existing files."""
    bb = _bb_dir(root)
    (bb / ".claude").mkdir(parents=True, exist_ok=True)
    (bb / "assets").mkdir(parents=True, exist_ok=True)
    return bb


def _validate_filename(name: str, *, allow_legacy: bool = False) -> str:
    raw = str(name or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Invalid brand brain filename")
    if raw.startswith(("/", "\\")) or ":" in raw:
        raise ValueError(f"Unsafe brand brain path: {name}")
    norm = raw.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Path traversal rejected: {name}")
    norm = "/".join(parts)
    if norm in CANONICAL_FILES:
        return norm
    if allow_legacy and len(parts) == 1 and LEGACY_FILE_RE.fullmatch(norm):
        return norm
    raise ValueError(f"Filename not in brand brain allowlist: {name}")


def _resolve_safe_file(root: Path, name: str, *, allow_legacy: bool = False) -> tuple[str, Path]:
    norm = _validate_filename(name, allow_legacy=allow_legacy)
    bb = _bb_dir(root).resolve()
    target = (bb / norm).resolve()
    try:
        target.relative_to(bb)
    except ValueError as exc:
        raise ValueError(f"Path escapes brand_brain directory: {name}") from exc
    return norm, target


def _file_stats(bb: Path, rel_name: str, kind: str) -> dict:
    p = bb / rel_name
    exists = p.is_file()
    content = p.read_text(encoding="utf-8", errors="replace") if exists else ""
    warnings = lint_em_dashes(content) if exists else []
    st = p.stat() if exists else None
    meta = CANONICAL_META.get(rel_name, {})
    if not exists:
        status = "missing"
    elif not content.strip():
        status = "empty"
    else:
        status = "present"
    return {
        "name": rel_name,
        "kind": kind,
        "title": meta.get("title") or rel_name,
        "description": meta.get("description") or ("Legacy brand brain module" if kind == "legacy" else ""),
        "priority": meta.get("priority") or "legacy",
        "status": status,
        "exists": exists,
        "size": int(st.st_size) if st else 0,
        "updated_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds") if st else None,
        "line_count": len(content.splitlines()) if content else 0,
        "em_dash_count": len(warnings),
    }


def list_files(root: Path) -> list[dict]:
    """Return metadata for all 9 canonical files plus any legacy numbered files."""
    bb = _bb_dir(root)
    rows = [_file_stats(bb, name, "canonical") for name in CANONICAL_FILES]
    if bb.is_dir():
        legacy = sorted(
            p.name for p in bb.iterdir()
            if p.is_file() and LEGACY_FILE_RE.fullmatch(p.name)
        )
        for name in legacy:
            rows.append(_file_stats(bb, name, "legacy"))
    return rows


def read_file(root: Path, name: str) -> dict:
    """Read a canonical (or legacy numbered) Brand Brain file safely."""
    norm, target = _resolve_safe_file(root, name, allow_legacy=True)
    exists = target.is_file()
    content = target.read_text(encoding="utf-8", errors="replace") if exists else ""
    warnings = lint_em_dashes(content)
    st = target.stat() if exists else None
    return {
        "name": norm,
        "exists": exists,
        "content": content,
        "size": int(st.st_size) if st else 0,
        "line_count": len(content.splitlines()) if content else 0,
        "updated_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds") if st else None,
        "em_dashes": warnings,
        "em_dash_count": len(warnings),
    }


def write_file(
    root: Path,
    name: str,
    content: str,
    auto_strip_em_dash: bool = True,
    log_change: bool = True,
) -> dict:
    """Write a canonical Brand Brain file safely, optionally stripping em dashes and logging."""
    norm, target = _resolve_safe_file(root, name, allow_legacy=False)
    bb = ensure_structure(root)
    raw = str(content or "")
    found_before = lint_em_dashes(raw)
    final = strip_em_dashes(raw) if auto_strip_em_dash else raw
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(final, encoding="utf-8")
    if log_change and norm != "recent-changes.md" and (bb / "recent-changes.md").is_file():
        log_recent_change(root, "Update", f"Updated {norm}")
    warnings = lint_em_dashes(final)
    st = target.stat()
    return {
        "name": norm,
        "exists": True,
        "content": final,
        "size": int(st.st_size),
        "line_count": len(final.splitlines()) if final else 0,
        "updated_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        "stripped_em_dashes": len(found_before) if auto_strip_em_dash else 0,
        "em_dashes": warnings,
        "em_dash_count": len(warnings),
    }


# ------------------------------------------------------------------ Markdown parsing helpers

def _read_text(root: Path, name: str) -> str:
    _, target = _resolve_safe_file(root, name, allow_legacy=True)
    if not target.is_file():
        return ""
    return target.read_text(encoding="utf-8", errors="replace")


def _is_placeholder(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return True
    if t.startswith("{") and t.endswith("}"):
        return True
    if re.search(r"\{Filled during Phase|\{todays_date\}|\{Brand Name\}", t, re.I):
        return True
    return False


def _split_h2_sections(md: str) -> dict[str, str]:
    """Split markdown into {heading_lower: body_text} keyed by '## Heading'."""
    sections: dict[str, str] = {}
    current = ""
    buf: list[str] = []
    for line in str(md or "").splitlines():
        if line.startswith("## "):
            if current:
                sections[current] = "\n".join(buf).strip()
            current = line[3:].strip()
            buf = []
        elif current:
            buf.append(line)
    if current:
        sections[current] = "\n".join(buf).strip()
    return sections


def _find_section(sections: dict[str, str], *prefixes: str) -> str:
    for pfx in prefixes:
        lp = pfx.lower()
        for k, v in sections.items():
            if k.lower() == lp or k.lower().startswith(lp):
                return v
    return ""


def _parse_md_table(block: str) -> list[dict[str, str]]:
    """Parse the first markdown pipe table inside a text block into a list of row dicts."""
    lines = [ln.strip() for ln in str(block or "").splitlines() if ln.strip()]
    tables: list[list[str]] = []
    cur: list[str] = []
    for ln in lines:
        if ln.startswith("|") and ln.endswith("|"):
            cur.append(ln)
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    if not tables:
        return []
    tlines = tables[0]
    if len(tlines) < 2:
        return []
    headers = [c.strip() for c in tlines[0].strip("|").split("|")]
    rows: list[dict[str, str]] = []
    for ln in tlines[1:]:
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
            continue
        while len(cells) < len(headers):
            cells.append("")
        rows.append({headers[i]: cells[i] for i in range(len(headers))})
    return rows


def _extract_bullets(block: str, keep_group_prefix: bool = False) -> list[str]:
    out: list[str] = []
    group = ""
    for raw in str(block or "").splitlines():
        ln = raw.strip()
        if not ln or ln == "---" or ln.startswith(">"):
            continue
        if ln.startswith("_") and ln.endswith("_"):
            continue
        if ln.startswith("**") and ln.endswith("**") and ":" not in ln:
            group = ln.strip("*").strip()
            continue
        if ln.startswith("### "):
            group = ln[4:].strip()
            continue
        m = re.match(r"^(?:[-*]|\d+\.)\s+(.+)$", ln)
        if m:
            item = m.group(1).strip()
            if _is_placeholder(item):
                continue
            if keep_group_prefix and group and not item.lower().startswith(group.lower()):
                out.append(f"[{group}] {item}")
            else:
                out.append(item)
    return out


def _extract_last_updated(md: str) -> str:
    m = re.search(r"(?im)^>\s*Last updated:\s*(.+)$", str(md or ""))
    return m.group(1).strip() if m else ""


def _read_brand_json(root: Path) -> dict:
    p = Path(root) / "brand_brain.json"
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except (OSError, ValueError):
            pass
    return {}


def _read_theme_json(root: Path) -> dict:
    p = Path(root) / "brand_theme.json"
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except (OSError, ValueError):
            pass
    return {}


# ------------------------------------------------------------------ Parsers

@_cached_parse
def parse_diagnosis(root: Path) -> dict:
    """Extract Brand Diagnosis and Living Brain sections from brand_brain/brain.md."""
    text = _read_text(root, "brain.md")
    sections = _split_h2_sections(text)

    about_raw = _find_section(sections, "About This Brand")
    about_lines = [ln.strip() for ln in about_raw.splitlines()
                   if ln.strip() and ln.strip() != "---" and not ln.strip().startswith(">")]
    about = " ".join(x for x in about_lines if not _is_placeholder(x))

    diag_raw = _find_section(sections, "Brand Diagnosis")
    diag_paras: list[str] = []
    fields: dict[str, str] = {}
    for raw in diag_raw.splitlines():
        ln = raw.strip()
        if not ln or ln == "---" or ln.startswith(">"):
            continue
        bm = re.match(r"^[-*]\s+\*\*([^*]+)\*\*:\s*(.+)$", ln)
        if bm:
            key = bm.group(1).strip().lower()
            val = bm.group(2).strip()
            if not _is_placeholder(val):
                fields[key] = val
            continue
        if not _is_placeholder(ln):
            diag_paras.append(ln)

    diagnosis_sentence = " ".join(diag_paras).strip()

    decisions_raw = _find_section(sections, "Key Decisions")
    key_decisions: list[dict[str, str]] = []
    for r in _parse_md_table(decisions_raw):
        d_val = r.get("Date") or r.get("date") or ""
        dec = r.get("Decision") or r.get("decision") or ""
        why = r.get("Why") or r.get("why") or ""
        if dec and not _is_placeholder(dec):
            key_decisions.append({"date": d_val, "decision": dec, "why": why})
    if not key_decisions and decisions_raw:
        for b in _extract_bullets(decisions_raw):
            key_decisions.append({"date": "", "decision": b, "why": ""})

    works = _extract_bullets(_find_section(sections, "What We Know Works"), keep_group_prefix=True)
    open_q = _extract_bullets(_find_section(sections, "Open Questions"))
    ideas = _extract_bullets(_find_section(sections, "Ideas to Explore"))
    avoid = _extract_bullets(_find_section(sections, "What to Avoid"))
    product_notes = _extract_bullets(_find_section(sections, "Product Notes"))

    return {
        "about": about,
        "diagnosis": diagnosis_sentence,
        "has_diagnosis": bool(diagnosis_sentence) and not _is_placeholder(diagnosis_sentence),
        "market_awareness": fields.get("market awareness level", "") or fields.get("market awareness", ""),
        "market_sophistication": fields.get("market sophistication", ""),
        "creative_diversity": fields.get("creative diversity", ""),
        "highest_intensity_persona": fields.get("highest-intensity persona", "") or fields.get("highest intensity persona", ""),
        "biggest_opportunity": fields.get("biggest opportunity", ""),
        "key_decisions": key_decisions,
        "what_works": works,
        "open_questions": open_q,
        "ideas_to_explore": ideas,
        "what_to_avoid": avoid,
        "product_notes": product_notes,
        "last_updated": _extract_last_updated(text),
    }


def _split_h3_sections(md: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current = ""
    buf: list[str] = []
    for line in str(md or "").splitlines():
        if line.startswith("### "):
            if current:
                sections[current] = "\n".join(buf).strip()
            current = line[4:].strip()
            buf = []
        elif current:
            buf.append(line)
    if current:
        sections[current] = "\n".join(buf).strip()
    return sections


def _parse_kv_bullets(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in str(block or "").splitlines():
        ln = raw.strip()
        m = re.match(r"^[-*]\s+\*\*([^*]+)\*\*:\s*(.+)$", ln)
        if m:
            val = m.group(2).strip()
            if not _is_placeholder(val):
                out[m.group(1).strip()] = val
    return out


@_cached_parse
def parse_avatars(root: Path) -> list[dict]:
    """Parse buyer personas from brand_brain/customer-avatars.md."""
    text = _read_text(root, "customer-avatars.md")
    if not text.strip():
        return []

    sections = _split_h2_sections(text)

    # Optional summary table fallback for share / intensity
    summary_map: dict[str, tuple[float | None, str]] = {}
    built_sec = _find_section(sections, "How These Were Built")
    for r in _parse_md_table(built_sec):
        av_name = (r.get("Avatar") or r.get("Persona") or "").strip().strip('"').lower()
        sh_raw = r.get("Approx. share") or r.get("Share") or ""
        int_raw = (r.get("Emotional intensity") or r.get("Intensity") or "").strip().lower()
        m_sh = re.search(r"(\d+(?:\.\d+)?)\s*%", sh_raw)
        if av_name:
            summary_map[av_name] = (float(m_sh.group(1)) if m_sh else None, int_raw)

    avatars: list[dict] = []
    for heading, body in sections.items():
        h_low = heading.lower()
        is_avatar_heading = bool(
            re.match(r"^(?:avatar|persona)\s+\d+", h_low)
            or "segment" in h_low
            or "### Grounded In" in body
            or "Represents approximately" in body
            or "### Who They Are" in body
        )
        if not is_avatar_heading:
            continue

        if ":" in heading:
            raw_name = heading.split(":", 1)[1].strip()
        else:
            raw_name = heading.strip()
        name = raw_name.strip().strip('"').strip("'").strip()
        if not name or _is_placeholder(name):
            continue

        # Parse role and share / emotional intensity header lines
        role = ""
        share_pct: float | None = None
        emotional_intensity = ""
        for raw in body.splitlines():
            ln = raw.strip()
            if ln.startswith("### "):
                break
            m_sh = re.search(r"(\d+(?:\.\d+)?)\s*%", ln)
            if m_sh and ("represent" in ln.lower() or "share" in ln.lower() or "customer base" in ln.lower()):
                share_pct = float(m_sh.group(1))
            m_int = re.search(r"emotional intensity\s*:\s*(low|medium|high)", ln, re.I)
            if m_int:
                emotional_intensity = m_int.group(1).lower()
            elif ln.startswith("*") and ln.endswith("*") and not role and "emotional intensity" not in ln.lower():
                role = ln.strip("*").strip()

        if name.lower() in summary_map:
            s_sh, s_int = summary_map[name.lower()]
            if share_pct is None and s_sh is not None:
                share_pct = s_sh
            if not emotional_intensity and s_int in ("low", "medium", "high"):
                emotional_intensity = s_int

        h3s = _split_h3_sections(body)
        grounded_block = _find_section(h3s, "Grounded In")
        inferred = bool(
            re.search(r"\b(?:inferred from|not yet grounded|hypothesis)\b", body, re.I)
        )
        quotes: list[str] = []
        for raw in grounded_block.splitlines():
            ln = raw.strip()
            if not ln or ln.startswith(">"):
                continue
            m_q = re.match(r'^[-*]\s+(?:["\u201c\'].+|[^"\n]*["\u201c][^"\n]{5,}["\u201d].*)$', ln)
            if m_q and not _is_placeholder(ln[2:].strip()):
                quotes.append(ln[2:].strip())

        grounded = (len(quotes) >= 2) and not inferred

        who = _parse_kv_bullets(_find_section(h3s, "Who They Are"))
        care = _parse_kv_bullets(_find_section(h3s, "What They Care About"))
        why_kv = _parse_kv_bullets(_find_section(h3s, "Why They Buy"))
        pain_points: list[str] = []
        for k, v in why_kv.items():
            if "pain" in k.lower():
                pain_points.append(v)
        emotional_driver = why_kv.get("Emotional driver", "")

        obj_block = _find_section(h3s, "What Almost Stops Them")
        objections: list[dict[str, str]] = []
        for r in _parse_md_table(obj_block):
            obj = (r.get("Objection") or "").strip().strip('"')
            reb = (r.get("What overcomes it") or "").strip()
            if obj and not _is_placeholder(obj):
                objections.append({"objection": obj, "rebuttal": reb})

        talk_kv = _parse_kv_bullets(_find_section(h3s, "How to Talk"))
        tone = talk_kv.get("Tone", "")
        hooks_raw = talk_kv.get("Hooks that work", "")
        avoid_raw = talk_kv.get("Hooks to avoid", "")

        def _split_hooks(s: str) -> list[str]:
            if not s or _is_placeholder(s):
                return []
            parts = [p.strip() for p in re.split(r',\s*(?=(?:[^"]*"[^"]*")*[^"]*$)', s) if p.strip()]
            return parts or [s]

        avatars.append({
            "name": name,
            "role": role,
            "share_pct": share_pct,
            "emotional_intensity": emotional_intensity,
            "grounded": grounded,
            "inferred": inferred,
            "quotes": quotes,
            "quote_count": len(quotes),
            "demographics": who,
            "values_care": care,
            "pain_points": pain_points,
            "emotional_driver": emotional_driver,
            "objections": objections,
            "tone": tone,
            "hooks": _split_hooks(hooks_raw),
            "hooks_to_avoid": _split_hooks(avoid_raw),
        })

    return avatars


@_cached_parse
def parse_brand_guidelines(root: Path) -> dict:
    """Parse brand-guidelines.md with fallback to brand_brain.json and brand_theme.json."""
    text = _read_text(root, "brand-guidelines.md")
    bb_json = _read_brand_json(root)
    theme_json = _read_theme_json(root)
    ident = bb_json.get("identity") or {}
    creative = bb_json.get("creative") or {}
    guard = bb_json.get("guardrails") or {}

    m_title = re.match(r"^#\s+Brand Guidelines:\s*(.+)$", text.splitlines()[0].strip(), re.I) if text.splitlines() else None
    brand_name = (m_title.group(1).strip() if m_title else "") or str(ident.get("name") or theme_json.get("name") or Path(root).name)
    if _is_placeholder(brand_name):
        brand_name = str(ident.get("name") or Path(root).name)

    sections = _split_h2_sections(text)
    overview_kv = _parse_kv_bullets(_find_section(sections, "Brand Overview"))
    store_url = overview_kv.get("Website", "")
    if not store_url and ident.get("store_domain"):
        dom = str(ident["store_domain"]).strip()
        store_url = dom if dom.startswith("http") else f"https://{dom}"

    voice_sec = _find_section(sections, "Brand Voice")
    voice_kv = _parse_kv_bullets(voice_sec)
    voice_h3 = _split_h3_sections(voice_sec)
    dos = _extract_bullets(_find_section(voice_h3, "Voice Do"))
    donts = _extract_bullets(_find_section(voice_h3, "Voice Don"))
    tone_table = _parse_md_table(_find_section(voice_h3, "Tone by Context"))

    vis_sec = _find_section(sections, "Visual Identity")
    vis_h3 = _split_h3_sections(vis_sec)
    colors: list[dict[str, str]] = []
    for r in _parse_md_table(_find_section(vis_h3, "Color Palette")):
        hx = (r.get("Hex") or "").strip()
        nm = (r.get("Color") or "").strip()
        rl = (r.get("Role") or "").strip()
        if hx and not _is_placeholder(hx):
            colors.append({"name": nm or hx, "hex": hx, "role": rl})
    if not colors and theme_json:
        found_from = theme_json.get("found_from") or {}
        for k, label in (("accent", "Primary Accent"), ("deep", "Secondary"), ("ink", "Text"), ("page", "Background"), ("paper", "Surface")):
            if theme_json.get(k):
                colors.append({"name": label, "hex": str(theme_json[k]), "role": str(found_from.get(k) or label)})

    typo = _parse_kv_bullets(_find_section(vis_h3, "Typography"))
    usps = _extract_bullets(_find_section(sections, "Unique Selling Propositions"))
    guardrails = _extract_bullets(_find_section(sections, "Brand Guardrails"))
    if not guardrails:
        for c in creative.get("banned_claims") or []:
            guardrails.append(f"Never claim: {c}")
        for m in creative.get("must_use") or []:
            guardrails.append(f"Always include: {m}")
        for r in guard.get("owner_rules") or []:
            guardrails.append(str(r))

    phrases = [p.strip().strip('"') for p in _extract_bullets(_find_section(sections, "Key Phrases"))]

    return {
        "brand_name": brand_name,
        "store_url": store_url,
        "category": overview_kv.get("Category") or str(ident.get("category") or ""),
        "story": overview_kv.get("Brand Story", ""),
        "mission": overview_kv.get("Mission", ""),
        "elevator_pitch": overview_kv.get("Elevator Pitch", ""),
        "brand_promise": overview_kv.get("Brand Promise", ""),
        "voice": {
            "personality": voice_kv.get("Personality") or str(creative.get("voice") or ""),
            "writes_like": voice_kv.get("Writes like", ""),
            "dos": dos,
            "donts": donts,
            "tone_by_context": tone_table,
        },
        "colors": colors,
        "typography": typo,
        "usps": usps,
        "guardrails": guardrails,
        "key_phrases": phrases,
    }


@_cached_parse
def parse_products(root: Path) -> dict:
    """Parse pricing summary, hero product, catalog, and best sellers from products-and-positioning.md."""
    text = _read_text(root, "products-and-positioning.md")
    bb_json = _read_brand_json(root)
    sections = _split_h2_sections(text)

    pricing_rows = _parse_md_table(_find_section(sections, "Pricing Summary"))
    pricing: dict[str, str] = {}
    for r in pricing_rows:
        m_key = (r.get("Metric") or "").strip()
        m_val = (r.get("Value") or "").strip()
        if m_key and m_val and not _is_placeholder(m_val):
            pricing[m_key] = m_val

    hero_product = pricing.get("Hero product", "")
    if not hero_product:
        hero_skus = (bb_json.get("catalog") or {}).get("hero_skus") or []
        if hero_skus:
            hero_product = str(hero_skus[0])

    catalog_sec = _find_section(sections, "Product Catalog")
    catalog_h3 = _split_h3_sections(catalog_sec)
    catalog: list[dict] = []
    for pname, pbody in catalog_h3.items():
        if _is_placeholder(pname):
            continue
        kv = _parse_kv_bullets(pbody)
        catalog.append({
            "name": pname.strip(),
            "price": kv.get("Price", ""),
            "url": kv.get("URL", ""),
            "what_it_is": kv.get("What it is", ""),
            "key_features": kv.get("Key features", ""),
            "who_buys": kv.get("Who buys it", ""),
            "core_benefit": kv.get("Core benefit", ""),
            "positioning_angle": kv.get("Positioning angle", ""),
        })

    best_sellers = _extract_bullets(_find_section(sections, "Best Sellers"))
    offers = _extract_bullets(_find_section(sections, "Bundles & Offers"))

    return {
        "pricing_summary": pricing,
        "hero_product": hero_product,
        "entry_product": pricing.get("Entry product") or pricing.get("Entry product (gold)", ""),
        "price_range": pricing.get("Price range", ""),
        "estimated_aov": pricing.get("Estimated AOV") or pricing.get("Average order value", ""),
        "catalog": catalog,
        "catalog_count": len(catalog),
        "best_sellers": best_sellers,
        "bundles_offers": offers,
    }


@_cached_parse
def parse_competitors(root: Path) -> dict:
    text = _read_text(root, "competitors.md")
    sections = _split_h2_sections(text)
    landscape = _parse_md_table(_find_section(sections, "Competitive Landscape"))
    differentiation = _extract_bullets(_find_section(sections, "Differentiation Summary"))
    gaps = _extract_bullets(_find_section(sections, "Gaps Worth Owning"))
    return {
        "landscape": landscape,
        "differentiation": differentiation,
        "gaps": gaps,
    }


@_cached_parse
def parse_recent_changes(root: Path) -> list[dict[str, str]]:
    text = _read_text(root, "recent-changes.md")
    sections = _split_h2_sections(text)
    rows = _parse_md_table(_find_section(sections, "Change Log"))
    out: list[dict[str, str]] = []
    for r in rows:
        dt = (r.get("Date") or r.get("date") or "").strip()
        tp = (r.get("Type") or r.get("type") or "").strip()
        ds = (r.get("Description") or r.get("description") or "").strip()
        if ds and not _is_placeholder(ds):
            out.append({"date": dt, "type": tp, "description": ds})
    return out


@_cached_parse
def parse_winning_ads(root: Path) -> dict:
    text = _read_text(root, "winning-ads.md")
    sections = _split_h2_sections(text)
    summary = _parse_md_table(_find_section(sections, "Summary", "Warehouse Performance"))
    losers = _parse_md_table(_find_section(sections, "What Has Not Worked"))
    ads: list[dict] = []
    for heading, body in sections.items():
        if re.match(r"^Ad\s+\d+", heading, re.I):
            kv = _parse_kv_bullets(body)
            ads.append({
                "title": heading,
                "format": kv.get("Format", ""),
                "hook": kv.get("Hook / Headline", "").strip('"'),
                "visual": kv.get("Visual", ""),
                "performance": kv.get("Performance", ""),
                "why_worked": kv.get("Why it worked", ""),
                "takeaway": kv.get("Takeaway", ""),
            })
    return {"summary": summary, "ads": ads, "losers": losers}


# ------------------------------------------------------------------ Grounding review (Phase 6)

def _synthesize_diagnosis(root: Path, gl: dict, prod: dict, avatars: list[dict], win_ads: dict) -> tuple[str, str, str, str]:
    """Build a concise 1-2 sentence Brand Diagnosis when brain.md lacks one (0 em dashes)."""
    bname = gl.get("brand_name") or Path(root).name
    hero = prod.get("hero_product") or (prod["catalog"][0]["name"] if prod.get("catalog") else "the core product")
    top_persona = ""
    hi_list = [a for a in avatars if a.get("emotional_intensity") == "high"]
    pick = hi_list[0] if hi_list else (avatars[0] if avatars else None)
    if pick:
        sh = f"{int(pick['share_pct']) if float(pick['share_pct']).is_integer() else pick['share_pct']}%" if pick.get("share_pct") is not None else "core share"
        top_persona = f"{pick['name']} ({sh}, {pick.get('emotional_intensity') or 'medium'})"
    else:
        top_persona = "Core buyer (unverified, add avatars)"

    grounded_cnt = sum(1 for a in avatars if a.get("grounded"))
    awareness = "Problem Aware to Solution Aware for cold audiences; Most Aware for repeat buyers."
    if grounded_cnt == 0 and avatars:
        opp = (
            f"Lead creative with {hero} and clear proof points while validating buyer objections "
            "with real post-purchase reviews."
        )
    else:
        opp = (
            f"Shift cold prospecting from generic catalogue ads to proof-led creative anchored on "
            f"{hero} for {pick['name'] if pick else 'high-intent buyers'}."
        )
    diag = strip_em_dashes(
        f"{bname}'s core commercial anchor is {hero}, while the strongest creative leverage sits with "
        f"{pick['name'] if pick else 'high-intent problem-aware buyers'}. "
        f"Focusing cold acquisition on clear proof and a single hero angle closes the gap between ad messaging and buyer motivation."
    )
    return diag, awareness, top_persona, strip_em_dashes(opp)


def _update_brain_diagnosis_section(brain_md: str, diag: str, awareness: str, hi_persona: str, opportunity: str) -> str:
    lines = brain_md.splitlines()
    out: list[str] = []
    i = 0
    replaced = False
    while i < len(lines):
        ln = lines[i]
        if ln.strip().lower().startswith("## brand diagnosis"):
            out.append(ln)
            i += 1
            while i < len(lines) and not lines[i].startswith("## "):
                i += 1
            out.append("")
            out.append("> The 1-2 sentence anchor for all creative strategy (Phase 6 grounding review).")
            out.append("")
            out.append(diag)
            out.append("")
            out.append(f"- **Market awareness level**: {awareness}")
            out.append(f"- **Highest-intensity persona**: {hi_persona}")
            out.append(f"- **Biggest opportunity**: {opportunity}")
            out.append("")
            out.append("---")
            out.append("")
            replaced = True
            continue
        out.append(ln)
        i += 1
    if not replaced:
        out.extend([
            "",
            "## Brand Diagnosis",
            "",
            diag,
            "",
            f"- **Market awareness level**: {awareness}",
            f"- **Highest-intensity persona**: {hi_persona}",
            f"- **Biggest opportunity**: {opportunity}",
        ])
    return strip_em_dashes("\n".join(out).rstrip() + "\n")


def grounding_review(root: Path) -> dict:
    """Run Phase 6 grounding & consistency audit across all 9 canonical files.

    Never fabricates customer quotes. Cleanly updates brain.md Brand Diagnosis
    (if unfilled) and Open Questions (if an inferred avatar is not yet flagged).
    """
    root = Path(root)
    bb = _bb_dir(root)
    files = list_files(root)
    canon_files = [f for f in files if f["kind"] == "canonical"]
    present_files = [f for f in canon_files if f["status"] == "present"]
    missing_files = [f["name"] for f in canon_files if f["status"] != "present"]

    # 1. All 9 canonical files present
    c_files_earned = round(20 * len(present_files) / len(CANONICAL_FILES))
    c_files = {
        "id": "files_present",
        "label": "All 9 canonical files present",
        "status": "pass" if not missing_files else ("warn" if len(present_files) >= 5 else "fail"),
        "weight": 20,
        "earned": c_files_earned,
        "detail": f"{len(present_files)}/{len(CANONICAL_FILES)} present" + (f" (missing: {', '.join(missing_files)})" if missing_files else ""),
    }

    # 2. Zero em dashes across all 9 files
    em_dash_files: dict[str, list[dict]] = {}
    total_em = 0
    for f in canon_files:
        if f["exists"]:
            txt = _read_text(root, f["name"])
            warns = lint_em_dashes(txt)
            if warns:
                em_dash_files[f["name"]] = warns
                total_em += len(warns)
    c_em = {
        "id": "zero_em_dashes",
        "label": "Zero em dashes across all 9 files",
        "status": "pass" if total_em == 0 else "fail",
        "weight": 15,
        "earned": 15 if total_em == 0 else 0,
        "detail": "0 em dashes detected" if total_em == 0 else f"{total_em} em dash(es) in: {', '.join(em_dash_files.keys())}",
    }

    # 3. Parse structured content
    gl = parse_brand_guidelines(root)
    prod = parse_products(root)
    avatars = parse_avatars(root)
    diag = parse_diagnosis(root)
    win_ads = parse_winning_ads(root)

    # Auto-sync missing Diagnosis or Open Questions for inferred avatars (never fabricate quotes!)
    updated_brain = False
    brain_path = bb / "brain.md"
    if brain_path.is_file():
        brain_txt = brain_path.read_text(encoding="utf-8", errors="replace")
        new_txt = brain_txt
        if not diag["has_diagnosis"]:
            d_sent, d_aw, d_hi, d_opp = _synthesize_diagnosis(root, gl, prod, avatars, win_ads)
            new_txt = _update_brain_diagnosis_section(new_txt, d_sent, d_aw, d_hi, d_opp)
        for av in avatars:
            if not av["grounded"]:
                marker = av["name"].lower()
                existing_oq = "\n".join(diag.get("open_questions") or []).lower()
                if marker not in existing_oq:
                    note = f"Avatar '{av['name']}' is inferred from site copy and pre-launch research, not verified customer reviews. Validate by pulling reviews."
                    new_txt = _insert_brain_bullet(new_txt, "Open Questions", note)
        if new_txt != brain_txt:
            brain_path.write_text(strip_em_dashes(new_txt), encoding="utf-8")
            updated_brain = True
            diag = parse_diagnosis(root)

    # 4. Avatar grounding check
    n_av = len(avatars)
    n_grounded = sum(1 for a in avatars if a["grounded"])
    n_inferred = sum(1 for a in avatars if not a["grounded"] and a["inferred"])
    n_unlabeled = sum(1 for a in avatars if not a["grounded"] and not a["inferred"])

    if n_av == 0:
        av_status, av_earned = "fail", 0
        av_detail = "No buyer personas found in customer-avatars.md"
    elif n_unlabeled > 0:
        av_status = "fail"
        av_earned = max(0, round(20 * n_grounded / n_av) - 5 * n_unlabeled)
        bad_names = [a["name"] for a in avatars if not a["grounded"] and not a["inferred"]]
        av_detail = f"{n_grounded}/{n_av} grounded, {n_inferred} labeled Inferred, {n_unlabeled} lacking quotes AND Inferred label ({', '.join(bad_names)})"
    elif n_grounded >= 2:
        av_status, av_earned = "pass", 20
        av_detail = f"{n_grounded}/{n_av} grounded in verbatim quotes" + (f", {n_inferred} honestly labeled Inferred" if n_inferred else "")
    elif n_grounded == 1:
        av_status, av_earned = "warn", 16
        av_detail = f"1/{n_av} grounded in verbatim quotes, {n_inferred} honestly labeled Inferred"
    else:
        av_status, av_earned = "warn", 14
        av_detail = f"0/{n_av} grounded in reviews; all {n_inferred} honestly labeled Inferred (no fabricated quotes)"

    c_av_ground = {
        "id": "avatar_grounding",
        "label": "Avatar quote grounding (2-3 quotes or explicit Inferred)",
        "status": av_status,
        "weight": 20,
        "earned": av_earned,
        "detail": av_detail,
    }

    # 5. Avatar share + intensity labels
    ranked_ok = sum(1 for a in avatars if a["share_pct"] is not None and a["emotional_intensity"] in ("low", "medium", "high"))
    if n_av > 0 and ranked_ok == n_av:
        r_status, r_earned = "pass", 10
        r_detail = f"All {n_av} avatars include % share and emotional intensity"
    elif ranked_ok > 0:
        r_status, r_earned = "warn", round(10 * ranked_ok / max(1, n_av))
        r_detail = f"{ranked_ok}/{n_av} avatars include both % share and emotional intensity"
    else:
        r_status, r_earned = "fail", 0
        r_detail = "Missing share % and emotional intensity labels on avatars"

    c_av_rank = {
        "id": "avatar_ranking",
        "label": "Avatar share % and emotional intensity ranking",
        "status": r_status,
        "weight": 10,
        "earned": r_earned,
        "detail": r_detail,
    }

    # 6. Brand Diagnosis check
    diag_fields_ok = bool(diag["market_awareness"]) + bool(diag["highest_intensity_persona"]) + bool(diag["biggest_opportunity"])
    if diag["has_diagnosis"] and diag_fields_ok == 3:
        d_status, d_earned = "pass", 15
        d_detail = "Brand Diagnosis, market awareness, highest-intensity persona, and biggest opportunity populated"
    elif diag["has_diagnosis"]:
        d_status, d_earned = "warn", 10
        d_detail = f"Diagnosis present ({diag_fields_ok}/3 structured subfields filled)"
    else:
        d_status, d_earned = "fail", 0
        d_detail = "Brand Diagnosis missing or unfilled in brain.md"

    c_diag = {
        "id": "brand_diagnosis",
        "label": "Brand Diagnosis and opportunity anchor",
        "status": d_status,
        "weight": 15,
        "earned": d_earned,
        "detail": d_detail,
    }

    # 7. Hero product consistency check
    hero = prod.get("hero_product", "").strip()
    brain_txt_low = _read_text(root, "brain.md").lower()
    prod_txt_low = _read_text(root, "products-and-positioning.md").lower()
    hero_tokens = [w for w in re.findall(r"[a-z0-9]+", hero.lower()) if len(w) >= 4][:3]
    hero_in_brain = bool(hero_tokens) and any(t in brain_txt_low for t in hero_tokens)
    hero_in_prod = bool(hero_tokens) and any(t in prod_txt_low for t in hero_tokens)
    if hero and hero_in_prod and hero_in_brain:
        h_status, h_earned = "pass", 10
        h_detail = f"Hero product consistent across files: {hero}"
    elif hero and hero_in_prod:
        h_status, h_earned = "warn", 6
        h_detail = f"Hero product '{hero}' listed in products-and-positioning.md, not referenced in brain.md"
    else:
        h_status, h_earned = "fail", 0
        h_detail = "Hero product missing or inconsistent across brand files"

    c_hero = {
        "id": "hero_consistency",
        "label": "Hero product consistency across files",
        "status": h_status,
        "weight": 10,
        "earned": h_earned,
        "detail": h_detail,
    }

    # 8. USP, voice & visual identity check
    has_usps = len(gl["usps"]) >= 3
    has_voice = bool(gl["voice"]["dos"]) and bool(gl["voice"]["donts"])
    has_phrases = len(gl["key_phrases"]) >= 1
    has_colors = len(gl["colors"]) >= 1
    v_pts = (3 if has_usps else (1 if gl["usps"] else 0)) + (3 if has_voice else 0) + (2 if has_phrases else 0) + (2 if has_colors else 0)
    if v_pts >= 9:
        v_status = "pass"
    elif v_pts >= 5:
        v_status = "warn"
    else:
        v_status = "fail"
    v_missing = []
    if not has_usps:
        v_missing.append("3+ USPs")
    if not has_voice:
        v_missing.append("Voice Do/Don't rules")
    if not has_phrases:
        v_missing.append("brand phrases")
    if not has_colors:
        v_missing.append("hex color palette")
    c_voice = {
        "id": "usp_voice_identity",
        "label": "USPs, voice rules, phrases, and color palette",
        "status": v_status,
        "weight": 10,
        "earned": v_pts,
        "detail": "USPs, voice rules, phrases, and colors verified" if not v_missing else f"Needs: {', '.join(v_missing)}",
    }

    checks = [c_files, c_em, c_av_ground, c_av_rank, c_diag, c_hero, c_voice]
    score = max(0, min(100, sum(c["earned"] for c in checks)))
    grade = "strong" if score >= 85 else ("good" if score >= 70 else ("needs_work" if score >= 45 else "incomplete"))
    warnings = [strip_em_dashes(f"{c['label']}: {c['detail']}") for c in checks if c["status"] != "pass"]

    summary = strip_em_dashes(
        f"Grounding review score {score}/100 ({grade}): "
        f"{len(present_files)}/9 files present, "
        f"{n_av} avatars ({n_grounded} grounded, {n_inferred} inferred, {n_unlabeled} unlabeled), "
        f"{total_em} em dashes."
    )

    return {
        "score": score,
        "grade": grade,
        "files_present": len(present_files),
        "files_total": len(CANONICAL_FILES),
        "missing_files": missing_files,
        "em_dash_count": total_em,
        "em_dash_files": em_dash_files,
        "avatars_total": n_av,
        "avatars_grounded": n_grounded,
        "avatars_inferred": n_inferred,
        "avatars_unlabeled": n_unlabeled,
        "diagnosis_present": diag["has_diagnosis"],
        "checks": checks,
        "warnings": warnings,
        "summary": summary,
        "updated_brain": updated_brain,
    }


# ------------------------------------------------------------------ Context compiler

@_cached_parse
def compute_brain_hash(root: Path) -> str:
    """Deterministic SHA-256 over the 9 canonical files and optional brand JSON configs."""
    h = hashlib.sha256()
    bb = _bb_dir(root)
    for name in CANONICAL_FILES:
        p = bb / name
        h.update(f"FILE:{name}\n".encode("utf-8"))
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            h.update(txt.encode("utf-8"))
        h.update(b"\n---\n")
    for extra in ("brand_brain.json", "brand_theme.json"):
        ep = Path(root) / extra
        if ep.is_file():
            h.update(f"CFG:{extra}\n".encode("utf-8"))
            h.update(ep.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").encode("utf-8"))
            h.update(b"\n---\n")
    return h.hexdigest()


@_cached_parse
def compile_context(root: Path, task_kind: str = "general", max_chars: int = 12000) -> dict:
    """Compile a deterministic, bounded prompt packet and structured brand context.

    Always places recent-changes.md and brain.md first in prompt_context.
    """
    root = Path(root)
    tk = str(task_kind or "general").strip().lower()
    gl = parse_brand_guidelines(root)
    prod = parse_products(root)
    avatars = parse_avatars(root)
    diag = parse_diagnosis(root)
    comp = parse_competitors(root)
    changes = parse_recent_changes(root)
    win_ads = parse_winning_ads(root)
    brain_hash = compute_brain_hash(root)

    if tk in ("creative", "ads", "ad_copy", "static", "video"):
        tail_order = ("winning-ads.md", "customer-avatars.md", "brand-guidelines.md", "products-and-positioning.md", "competitors.md")
    elif tk in ("landing", "cro", "lp"):
        tail_order = ("brand-guidelines.md", "products-and-positioning.md", "customer-avatars.md", "competitors.md", "winning-ads.md")
    elif tk in ("seo", "aeo", "content"):
        tail_order = ("products-and-positioning.md", "competitors.md", "brand-guidelines.md", "customer-avatars.md", "winning-ads.md")
    else:
        tail_order = ("brand-guidelines.md", "customer-avatars.md", "products-and-positioning.md", "winning-ads.md", "competitors.md")

    ordered_files = ("recent-changes.md", "brain.md", *tail_order)
    budget = max(400, int(max_chars or 12000))
    chunks: list[str] = []
    used = 0
    for idx, fname in enumerate(ordered_files):
        txt = strip_em_dashes(_read_text(root, fname)).strip()
        if not txt:
            continue
        header = f"=== {fname} ===\n"
        remaining = budget - used
        if remaining <= len(header) + 40:
            break
        # Give priority files recent-changes.md and brain.md generous slices, leave room for downstream sections
        slice_cap = remaining - len(header)
        if idx == 0:
            slice_cap = min(slice_cap, max(800, int(budget * 0.25)))
        elif idx == 1:
            slice_cap = min(slice_cap, max(1200, int(budget * 0.30)))
        else:
            slice_cap = min(slice_cap, max(600, int(budget * 0.20)))
        snippet = txt[:slice_cap].rstrip()
        if len(txt) > len(snippet):
            snippet = snippet[: max(0, len(snippet) - 16)].rstrip() + "\n[truncated]"
        block = header + snippet + "\n\n"
        if used + len(block) > budget:
            block = block[: max(0, budget - used)]
        chunks.append(block)
        used += len(block)

    prompt_context = strip_em_dashes("".join(chunks).strip())[:budget]
    summary = strip_em_dashes(
        f"{gl['brand_name']} ({gl['category'] or 'DTC Brand'}) | "
        f"Hero: {prod['hero_product'] or 'n/a'} | "
        f"Avatars: {len(avatars)} | Catalog: {prod['catalog_count']} | "
        f"Diagnosis: {diag['diagnosis'] or 'pending'}"
    )

    return {
        "brain_hash": brain_hash,
        "task_kind": tk,
        "summary": summary,
        "prompt_context": prompt_context,
        "brand_name": gl["brand_name"],
        "store_url": gl["store_url"],
        "colors": gl["colors"],
        "hero_product": prod["hero_product"],
        "diagnosis": diag,
        "avatars": avatars,
        "products": prod,
        "guardrails": gl["guardrails"],
        "voice": gl["voice"],
        "usps": gl["usps"],
        "key_phrases": gl["key_phrases"],
        "competitors": comp,
        "winning_ads": win_ads,
        "recent_changes": changes,
    }


# ------------------------------------------------------------------ Living Auto-Update APIs

def _default_recent_changes(brand_name: str, url: str = "") -> str:
    today = date.today().isoformat()
    src = f" from {url}" if url else ""
    return strip_em_dashes(
        f"# Recent Changes: {brand_name}\n\n"
        "> Log launches, pivots, promos, and anything that changes the brand context.\n"
        "> Any AI reading this folder should read this file first to know what is new.\n"
        f"> Last updated: {today}\n\n"
        "---\n\n"
        "## How to Use This File\n\n"
        "Newest entries go at the top.\n\n"
        "## Change Log\n\n"
        "| Date | Type | Description |\n"
        "|------|------|-------------|\n"
        f"| {today} | Setup | Brand brain initialized{src} |\n"
    )


def _default_brain_md(brand_name: str, about: str = "") -> str:
    today = date.today().isoformat()
    about_txt = strip_em_dashes(about) or f"{brand_name} living intelligence layer."
    return strip_em_dashes(
        f"# {brand_name} Brain\n\n"
        "> This is a living document. Update it after every meaningful decision, learning, or insight.\n"
        f"> Last updated: {today}\n\n"
        "---\n\n"
        "## About This Brand\n\n"
        f"{about_txt}\n\n"
        "---\n\n"
        "## Brand Diagnosis\n\n"
        "> The 1-2 sentence anchor for all creative strategy.\n\n"
        "{Filled during Phase 6 grounding review}\n\n"
        "- **Market awareness level**: {Unaware / Problem Aware / Solution Aware / Product Aware / Most Aware}\n"
        "- **Highest-intensity persona**: {persona}\n"
        "- **Biggest opportunity**: {opportunity}\n\n"
        "---\n\n"
        "## Key Decisions\n\n"
        "_Log important decisions here so you never have to re-explain them._\n\n"
        "| Date | Decision | Why |\n"
        "|------|----------|-----|\n"
        f"| {today} | Brand brain initialized | Initial setup |\n\n"
        "---\n\n"
        "## What We Know Works\n\n"
        "_Copy angles, products, channels, tactics that have proven themselves._\n\n"
        "---\n\n"
        "## Open Questions\n\n"
        "_Things worth figuring out. Answer them here when you do._\n\n"
        "---\n\n"
        "## Ideas to Explore\n\n"
        "_Future angles, product ideas, positioning tests worth considering._\n\n"
        "---\n\n"
        "## What to Avoid\n\n"
        "_Things that do not fit the brand, lessons learned the hard way._\n\n"
        "---\n\n"
        "## Product Notes\n\n"
        "_Anything the AI should know about specific products: limitations, common questions, seasonal behavior._\n"
    )


def _update_last_updated(md: str, today: str) -> str:
    if re.search(r"(?im)^>\s*Last updated:", md):
        return re.sub(r"(?im)^(>\s*Last updated:\s*).*$", rf"\g<1>{today}", md, count=1)
    return md


def _escape_cell(val: str) -> str:
    s = strip_em_dashes(str(val or ""))
    s = " ".join(s.split())
    return s.replace("|", "/")


def log_recent_change(root: Path, change_type: str, description: str, entry_date: str | None = None) -> dict:
    """Prepend a new row at the top of the Change Log table in recent-changes.md."""
    root = Path(root)
    ensure_structure(root)
    bb = _bb_dir(root)
    p = bb / "recent-changes.md"
    today = entry_date or date.today().isoformat()
    ctype = _escape_cell(change_type or "Update")
    desc = _escape_cell(description)
    if not desc:
        raise ValueError("Change description is required")

    if not p.is_file() or not p.read_text(encoding="utf-8", errors="replace").strip():
        gl = parse_brand_guidelines(root)
        p.write_text(_default_recent_changes(gl["brand_name"], gl["store_url"]), encoding="utf-8")

    text = p.read_text(encoding="utf-8", errors="replace")
    text = _update_last_updated(text, today)
    new_row = f"| {today} | {ctype} | {desc} |"
    lines = text.splitlines()

    inserted = False
    for i, ln in enumerate(lines):
        if ln.strip().startswith("|") and "date" in ln.lower() and "description" in ln.lower():
            # Find separator row |---|---|---|
            sep_idx = i + 1 if i + 1 < len(lines) and re.match(r"^\|\s*[-:]+\s*\|", lines[i + 1].strip()) else i
            # Avoid duplicating identical top row
            if sep_idx + 1 < len(lines) and lines[sep_idx + 1].strip() == new_row:
                inserted = True
                break
            lines.insert(sep_idx + 1, new_row)
            inserted = True
            break

    if not inserted:
        lines.extend(["", "## Change Log", "", "| Date | Type | Description |", "|------|------|-------------|", new_row])

    final = strip_em_dashes("\n".join(lines).rstrip() + "\n")
    p.write_text(final, encoding="utf-8")
    return {"ok": True, "date": today, "type": ctype, "description": desc}


def _insert_brain_bullet(brain_md: str, heading: str, bullet_text: str) -> str:
    clean = strip_em_dashes(bullet_text).strip()
    if not clean:
        return brain_md
    lines = brain_md.splitlines()
    target_idx = -1
    for i, ln in enumerate(lines):
        if ln.strip().lower() == f"## {heading.lower()}":
            target_idx = i
            break
    if target_idx < 0:
        lines.extend(["", f"## {heading}", "", f"- {clean}"])
        return "\n".join(lines).rstrip() + "\n"

    end_idx = target_idx + 1
    while end_idx < len(lines) and not lines[end_idx].startswith("## ") and lines[end_idx].strip() != "---":
        end_idx += 1

    # Deduplicate inside section
    sec_body = "\n".join(lines[target_idx:end_idx]).lower()
    if clean.lower() in sec_body:
        return brain_md

    ins_at = end_idx
    while ins_at > target_idx + 1 and not lines[ins_at - 1].strip():
        ins_at -= 1
    lines.insert(ins_at, f"- {clean}")
    return "\n".join(lines).rstrip() + "\n"


def _insert_decision_row(brain_md: str, dt: str, decision: str, why: str) -> str:
    row = f"| {dt} | {_escape_cell(decision)} | {_escape_cell(why or '-')} |"
    lines = brain_md.splitlines()
    target_idx = -1
    for i, ln in enumerate(lines):
        if ln.strip().lower() == "## key decisions":
            target_idx = i
            break
    if target_idx < 0:
        lines.extend(["", "## Key Decisions", "", "| Date | Decision | Why |", "|------|----------|-----|", row])
        return "\n".join(lines).rstrip() + "\n"

    end_idx = target_idx + 1
    while end_idx < len(lines) and not lines[end_idx].startswith("## ") and lines[end_idx].strip() != "---":
        end_idx += 1

    last_tbl = -1
    for j in range(target_idx + 1, end_idx):
        if lines[j].strip().startswith("|"):
            last_tbl = j
    if last_tbl >= 0:
        if any(lines[k].strip() == row for k in range(target_idx + 1, end_idx)):
            return brain_md
        lines.insert(last_tbl + 1, row)
    else:
        ins_at = end_idx
        while ins_at > target_idx + 1 and not lines[ins_at - 1].strip():
            ins_at -= 1
        lines[ins_at:ins_at] = ["", "| Date | Decision | Why |", "|------|----------|-----|", row]
    return "\n".join(lines).rstrip() + "\n"


def append_learning(
    root: Path,
    section: str,
    entry: str,
    why: str = "",
    entry_date: str | None = None,
) -> dict:
    """Append an entry to Key Decisions / What We Know Works / What to Avoid / Open Questions / Ideas to Explore."""
    root = Path(root)
    ensure_structure(root)
    sec_norm = _BRAIN_SECTION_ALIASES.get(str(section or "").strip().lower())
    if not sec_norm:
        raise ValueError(f"Unknown brain.md section: {section}")
    clean_entry = strip_em_dashes(str(entry or "")).strip()
    if not clean_entry:
        raise ValueError("Learning entry is required")
    clean_why = strip_em_dashes(str(why or "")).strip()
    today = entry_date or date.today().isoformat()

    p = _bb_dir(root) / "brain.md"
    if not p.is_file() or not p.read_text(encoding="utf-8", errors="replace").strip():
        gl = parse_brand_guidelines(root)
        p.write_text(_default_brain_md(gl["brand_name"], gl["elevator_pitch"]), encoding="utf-8")

    text = _update_last_updated(p.read_text(encoding="utf-8", errors="replace"), today)
    if sec_norm == "Key Decisions":
        text = _insert_decision_row(text, today, clean_entry, clean_why)
    else:
        bullet = f"{clean_entry} ({clean_why})" if clean_why else clean_entry
        text = _insert_brain_bullet(text, sec_norm, bullet)

    final = strip_em_dashes(text)
    p.write_text(final, encoding="utf-8")
    return {"ok": True, "section": sec_norm, "entry": clean_entry, "why": clean_why, "date": today}


def record_winning_ad(root: Path, ad: dict) -> dict:
    """Add a formatted winning ad block to winning-ads.md (zero em dashes)."""
    root = Path(root)
    ensure_structure(root)
    p = _bb_dir(root) / "winning-ads.md"
    today = date.today().isoformat()
    gl = parse_brand_guidelines(root)
    if not p.is_file() or not p.read_text(encoding="utf-8", errors="replace").strip():
        text = (
            f"# Winning Ads: {gl['brand_name']}\n\n"
            f"> Last updated: {today}\n"
            "> Populated from Meta performance and logged winners. Update after any strong performer.\n\n"
            "---\n"
        )
    else:
        text = p.read_text(encoding="utf-8", errors="replace")

    text = re.sub(r"(?im)^_No winning ads provided.*_\s*$", "", text)
    text = _update_last_updated(text, today)

    existing_nums = [int(m.group(1)) for m in re.finditer(r"(?m)^##\s+Ad\s+(\d+)\b", text)]
    next_num = (max(existing_nums) + 1) if existing_nums else 1

    name = strip_em_dashes(str(ad.get("name") or ad.get("ad_name") or f"Winner {next_num}")).strip()
    fmt = strip_em_dashes(str(ad.get("format") or "Not specified")).strip()
    hook = strip_em_dashes(str(ad.get("hook") or ad.get("headline") or "Not captured")).strip().strip('"')
    visual = strip_em_dashes(str(ad.get("visual") or "Not specified")).strip()
    why_w = strip_em_dashes(str(ad.get("why_worked") or ad.get("why") or "Strong ROAS / purchase efficiency")).strip()
    takeaway = strip_em_dashes(str(ad.get("takeaway") or "Scale winning creative angle with controlled budget tests.")).strip()

    perf_parts = []
    if ad.get("roas") not in (None, ""):
        perf_parts.append(f"ROAS {ad['roas']}")
    if ad.get("spend") not in (None, ""):
        perf_parts.append(f"Spend {ad['spend']}")
    if ad.get("purchases") not in (None, ""):
        perf_parts.append(f"{ad['purchases']} purchases")
    perf_line = ", ".join(perf_parts)

    block_lines = [
        f"## Ad {next_num}: {name}",
        "",
        f"- **Format**: {fmt}",
        f'- **Hook / Headline**: "{hook}"' if hook != "Not captured" else "- **Hook / Headline**: Not captured",
        f"- **Visual**: {visual}",
    ]
    if perf_line:
        block_lines.append(f"- **Performance**: {perf_line}")
    block_lines.extend([
        f"- **Why it worked**: {why_w}",
        f"- **Takeaway**: {takeaway}",
        "",
    ])
    block = "\n".join(block_lines)

    # Insert before "## What Has Not Worked" if present
    m_loser = re.search(r"(?m)^##\s+What Has Not Worked\b", text)
    if m_loser:
        idx = m_loser.start()
        text = text[:idx].rstrip() + "\n\n" + block + "\n---\n\n" + text[idx:].lstrip()
    else:
        text = text.rstrip() + "\n\n" + block

    final = strip_em_dashes(text.rstrip() + "\n")
    p.write_text(final, encoding="utf-8")
    return {"ok": True, "ad_number": next_num, "name": name}


def _extract_ad_metrics_from_duckdb(root: Path) -> tuple[list[dict], str] | None:
    db = Path(root) / "warehouse.duckdb"
    if not db.is_file():
        return None
    try:
        import duckdb
        con = duckdb.connect(str(db), read_only=True)
        try:
            tbls = {r[0] for r in con.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()}
            if "meta_daily_insights" not in tbls:
                return None
            cols = {r[0] for r in con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'main' AND table_name = 'meta_daily_insights'"
            ).fetchall()}
            has_cre = "meta_creatives" in tbls
            id_col = "ad_id" if "ad_id" in cols else ("entity_id" if "entity_id" in cols else "")
            name_col = "entity_name" if "entity_name" in cols else ("ad_name" if "ad_name" in cols else "")
            if not id_col:
                return None
            if has_cre:
                q = f"""
                    SELECT m.{id_col} AS ad_id,
                           COALESCE(MAX(c.ad_name), {f'MAX(m.{name_col})' if name_col else 'NULL'}, m.{id_col}) AS ad_name,
                           MAX(c.campaign_name) AS campaign_name,
                           MAX(c.format) AS format,
                           MAX(c.headline) AS headline,
                           MAX(c.primary_text) AS primary_text,
                           SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                           SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purchases,
                           SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS purchase_value,
                           SUM(TRY_CAST(m.impressions AS DOUBLE)) AS impressions,
                           SUM(TRY_CAST(m.link_clicks AS DOUBLE)) AS link_clicks,
                           MIN(m.date) AS min_date,
                           MAX(m.date) AS max_date
                    FROM main.meta_daily_insights m
                    LEFT JOIN main.meta_creatives c ON m.{id_col} = c.ad_id
                    WHERE m.level = 'ad' AND m.{id_col} IS NOT NULL
                    GROUP BY m.{id_col}
                    HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) > 0
                """
            else:
                q = f"""
                    SELECT m.{id_col} AS ad_id,
                           {f'MAX(m.{name_col})' if name_col else f'm.{id_col}'} AS ad_name,
                           '' AS campaign_name,
                           'unknown' AS format,
                           '' AS headline,
                           '' AS primary_text,
                           SUM(TRY_CAST(m.spend AS DOUBLE)) AS spend,
                           SUM(TRY_CAST(m.purchases AS DOUBLE)) AS purchases,
                           SUM(TRY_CAST(m.purchase_value AS DOUBLE)) AS purchase_value,
                           SUM(TRY_CAST(m.impressions AS DOUBLE)) AS impressions,
                           SUM(TRY_CAST(m.link_clicks AS DOUBLE)) AS link_clicks,
                           MIN(m.date) AS min_date,
                           MAX(m.date) AS max_date
                    FROM main.meta_daily_insights m
                    WHERE m.level = 'ad' AND m.{id_col} IS NOT NULL
                    GROUP BY m.{id_col}
                    HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) > 0
                """
            cur = con.execute(q)
            col_names = [d[0] for d in cur.description]
            rows = [dict(zip(col_names, r)) for r in cur.fetchall()]
            return (rows, "duckdb") if rows else None
        finally:
            con.close()
    except Exception:
        return None


def _extract_ad_metrics_from_csv(root: Path) -> tuple[list[dict], str] | None:
    meta_dir = Path(root) / "meta"
    if not meta_dir.is_dir():
        return None
    for fname in ("insights_ad_daily.csv", "insights_ad_monthly.csv"):
        fp = meta_dir / fname
        if not fp.is_file():
            continue
        agg: dict[str, dict] = {}
        try:
            with fp.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                for r in reader:
                    key = (r.get("ad_id") or r.get("ad_name") or "").strip()
                    if not key:
                        continue
                    sp = float(r.get("spend") or 0)
                    pu = float(r.get("purchases") or r.get("website_purchases") or 0)
                    pv = float(r.get("purchase_value") or r.get("website_purchase_value") or 0)
                    im = float(r.get("impressions") or 0)
                    cl = float(r.get("link_clicks") or 0)
                    dt = (r.get("date_stop") or r.get("date_start") or r.get("date") or r.get("month") or "")[:10]
                    cur = agg.setdefault(key, {
                        "ad_id": key,
                        "ad_name": (r.get("ad_name") or key).strip(),
                        "campaign_name": (r.get("campaign_name") or "").strip(),
                        "format": (r.get("format") or "unknown").strip(),
                        "headline": "",
                        "primary_text": "",
                        "spend": 0.0,
                        "purchases": 0.0,
                        "purchase_value": 0.0,
                        "impressions": 0.0,
                        "link_clicks": 0.0,
                        "min_date": dt,
                        "max_date": dt,
                    })
                    cur["spend"] += sp
                    cur["purchases"] += pu
                    cur["purchase_value"] += pv
                    cur["impressions"] += im
                    cur["link_clicks"] += cl
                    if dt and (not cur["min_date"] or dt < cur["min_date"]):
                        cur["min_date"] = dt
                    if dt and (not cur["max_date"] or dt > cur["max_date"]):
                        cur["max_date"] = dt
        except Exception:
            continue
        rows = [v for v in agg.values() if v["spend"] > 0]
        if rows:
            return rows, f"csv:{fname}"
    return None


def sync_meta_winners(root: Path) -> dict:
    """Pull top ROAS/spend winning ads and losing ads from DuckDB or meta/ CSVs into Brand Brain."""
    root = Path(root)
    ensure_structure(root)
    res = _extract_ad_metrics_from_duckdb(root) or _extract_ad_metrics_from_csv(root)
    if not res:
        return {"ok": False, "reason": "No Meta ad performance data found in warehouse.duckdb or meta/", "winners": [], "losers": [], "total_ads_analyzed": 0}

    raw_rows, source = res
    ads: list[dict] = []
    for r in raw_rows:
        sp = float(r.get("spend") or 0)
        pu = float(r.get("purchases") or 0)
        pv = float(r.get("purchase_value") or 0)
        im = float(r.get("impressions") or 0)
        cl = float(r.get("link_clicks") or 0)
        if sp <= 0:
            continue
        roas = round(pv / sp, 2) if sp > 0 else 0.0
        cpa = round(sp / pu, 0) if pu > 0 else None
        ctr = round(cl * 100 / im, 2) if im > 0 else 0.0
        hl = " ".join(str(r.get("headline") or "").split("|||")[0].split())
        pt = " ".join(str(r.get("primary_text") or "").split("|||")[0].split())
        ads.append({
            "ad_id": str(r.get("ad_id") or ""),
            "ad_name": strip_em_dashes(str(r.get("ad_name") or r.get("ad_id") or "Ad")).strip(),
            "campaign_name": strip_em_dashes(str(r.get("campaign_name") or "")).strip(),
            "format": strip_em_dashes(str(r.get("format") or "unknown")).strip() or "unknown",
            "headline": strip_em_dashes(hl)[:140],
            "primary_text": strip_em_dashes(pt)[:240],
            "spend": round(sp, 2),
            "purchases": int(round(pu)),
            "purchase_value": round(pv, 2),
            "roas": roas,
            "cpa": cpa,
            "ctr": ctr,
            "min_date": str(r.get("min_date") or "")[:10],
            "max_date": str(r.get("max_date") or "")[:10],
        })

    max_spend = max((a["spend"] for a in ads), default=0.0)
    min_meaningful = min(10000.0, max(50.0, max_spend * 0.05))
    max_pu = max((a["purchases"] for a in ads), default=0)

    winners = sorted(
        [a for a in ads if a["purchases"] >= 1 and a["spend"] >= min_meaningful and a["roas"] >= 1.5],
        key=lambda a: (a["purchases"] >= 2 if max_pu >= 5 else True, a["roas"], a["purchases"], a["spend"]),
        reverse=True,
    )
    if not winners:
        winners = sorted(
            [a for a in ads if a["purchases"] >= 1],
            key=lambda a: (a["roas"], a["purchases"], a["spend"]),
            reverse=True,
        )
    winners = winners[:8]

    winner_ids = {w["ad_id"] for w in winners}
    losers = sorted(
        [a for a in ads if a["ad_id"] not in winner_ids and a["spend"] >= min_meaningful and (a["purchases"] == 0 or a["roas"] < 1.5)],
        key=lambda a: a["spend"],
        reverse=True,
    )[:8]

    today = date.today().isoformat()
    gl = parse_brand_guidelines(root)
    wa_path = _bb_dir(root) / "winning-ads.md"
    existing_wa = wa_path.read_text(encoding="utf-8", errors="replace") if wa_path.is_file() else ""

    # Preserve custom ## Summary and ## Ad N sections from existing winning-ads.md if already present
    existing_summary_block = ""
    existing_ad_blocks: list[str] = []
    if existing_wa:
        for h, b in _split_h2_sections(existing_wa).items():
            clean_b = re.sub(r"(?:\n---\s*)+$", "", b.strip()).strip()
            if h.lower() == "summary" and clean_b:
                existing_summary_block = f"## Summary\n\n{clean_b}"
            elif re.match(r"^Ad\s+\d+", h, re.I) and clean_b:
                existing_ad_blocks.append(f"## {h}\n\n{clean_b}")

    lines = [
        f"# Winning Ads: {gl['brand_name']}",
        "",
        f"> Last updated: {today}",
        f"> Synced from {source} ({len(ads)} ads analyzed). Update after any strong performer.",
        "",
        "---",
        "",
    ]
    if existing_summary_block:
        lines.extend([existing_summary_block, "", "---", ""])
    lines.extend([
        "## Warehouse Performance Summary",
        "",
        "| Ad Name | Format | Spend | Purchases | CPA | ROAS | Window |",
        "|---------|--------|-------|-----------|-----|------|--------|",
    ])
    for w in winners:
        cpa_txt = f"{w['cpa']:.0f}" if w["cpa"] is not None else "n/a"
        win_txt = f"{w['min_date']} to {w['max_date']}" if w["min_date"] and w["max_date"] else "-"
        lines.append(
            f"| {_escape_cell(w['ad_name'])} | {_escape_cell(w['format'])} | {w['spend']:.0f} | "
            f"{w['purchases']} | {cpa_txt} | {w['roas']:.2f} | {win_txt} |"
        )
    if not winners:
        lines.append("| None found | - | 0 | 0 | n/a | 0.00 | - |")

    lines.extend(["", "---", ""])
    if existing_ad_blocks:
        lines.append("\n\n".join(existing_ad_blocks))
        lines.extend(["", "---", ""])
    else:
        for idx, w in enumerate(winners[:5], start=1):
            hl = w["headline"] or "Not captured"
            pt = w["primary_text"] or "Not captured"
            lines.extend([
                f"## Ad {idx}: {w['ad_name']}",
                "",
                f"- **Format**: {w['format']}",
                f'- **Hook / Headline**: "{hl}"' if hl != "Not captured" else "- **Hook / Headline**: Not captured",
                f"- **Visual**: {w['campaign_name'] or 'Meta campaign creative'}",
                f"- **Performance**: ROAS {w['roas']:.2f}, Spend {w['spend']:.0f}, {w['purchases']} purchases",
                f"- **Why it worked**: {pt if pt != 'Not captured' else 'Outperformed account baseline ROAS'}",
                f"- **Takeaway**: Strong {w['format']} performer ({w['roas']:.2f} ROAS); use as creative benchmark.",
                "",
            ])
        lines.extend(["---", ""])

    lines.extend([
        "## What Has Not Worked",
        "",
        "| Ad Name | Format | Spend | Purchases | ROAS |",
        "|---------|--------|-------|-----------|------|",
    ])
    for l in losers:
        lines.append(
            f"| {_escape_cell(l['ad_name'])} | {_escape_cell(l['format'])} | {l['spend']:.0f} | {l['purchases']} | {l['roas']:.2f} |"
        )
    if not losers:
        lines.append("| None flagged | - | 0 | 0 | 0.00 |")

    wa_final = strip_em_dashes("\n".join(lines).rstrip() + "\n")
    wa_path.write_text(wa_final, encoding="utf-8")

    # Update brain.md with top winner and worst bleeder learnings
    if winners:
        top = winners[0]
        append_learning(
            root,
            "What We Know Works",
            f"Meta winner '{top['ad_name']}' ({top['format']}): {top['roas']:.2f} ROAS across {top['purchases']} purchases (spend {top['spend']:.0f})",
        )
    if losers:
        worst = losers[0]
        append_learning(
            root,
            "What to Avoid",
            f"Meta bleeder '{worst['ad_name']}' ({worst['format']}): spent {worst['spend']:.0f} at {worst['roas']:.2f} ROAS ({worst['purchases']} purchases)",
        )

    log_recent_change(
        root,
        "Meta Sync",
        f"Synced {len(winners)} winning and {len(losers)} underperforming ads from {source} ({len(ads)} total ads analyzed)",
    )

    return {
        "ok": True,
        "source": source,
        "total_ads_analyzed": len(ads),
        "winners": winners,
        "losers": losers,
    }


# ------------------------------------------------------------------ Assets Index & Website Import

def sync_assets_index(root: Path) -> dict:
    """Scan brand_brain/assets/ for product folders and images, plus fallback root logo."""
    root = Path(root)
    assets_dir = _assets_dir(root)
    by_product: dict[str, list[dict]] = {}
    total_images = 0

    if assets_dir.is_dir():
        for item in sorted(assets_dir.rglob("*")):
            if not item.is_file():
                continue
            if item.suffix.lower() not in ASSET_EXTENSIONS:
                continue
            rel = item.relative_to(assets_dir).as_posix()
            parts = rel.split("/")
            group = parts[0] if len(parts) > 1 else "Brand & General"
            by_product.setdefault(group, []).append({
                "path": rel,
                "name": item.name,
                "size": int(item.stat().st_size),
                "ext": item.suffix.lower().lstrip("."),
            })
            total_images += 1

    products = [
        {"name": prod, "count": len(imgs), "images": imgs}
        for prod, imgs in sorted(by_product.items(), key=lambda kv: kv[0].lower())
    ]

    logo: str | None = None
    for cand in ("logo.svg", "logo.png", "logo.webp", "logo.jpg", "logo.jpeg"):
        if (root / cand).is_file():
            logo = "/api/brand/logo"
            break
    if not logo and assets_dir.is_dir():
        for p in sorted(assets_dir.iterdir()):
            if p.is_file() and "logo" in p.stem.lower() and p.suffix.lower() in ASSET_EXTENSIONS:
                logo = f"/api/desk/brandbrain/asset?path={urllib.parse.quote(p.name)}"
                break

    return {
        "assets_dir": str(assets_dir),
        "product_count": len([p for p in products if p["name"] != "Brand & General"]),
        "folder_count": len(products),
        "image_count": total_images,
        "products": products,
        "logo": logo,
    }


def _clean_product_folder_name(title: str) -> str:
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]+", "", str(title or ""))
    t = t.replace("/", "-").replace("\\", "-")
    t = re.sub(r'[<>:"|?*]+', " ", t)
    t = re.sub(r"\s+", " ", t).strip().rstrip(".")
    return t[:96] or "Product"


def _strip_html(raw: str) -> str:
    txt = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", str(raw or ""))
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = _html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _normalize_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        raise ValueError("Website URL is required")
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ValueError(f"Invalid website URL: {url}")
    return f"{p.scheme}://{p.netloc}".rstrip("/")


def _default_fetcher(url: str, timeout: int = 12) -> tuple[int, bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
            "Accept": "text/html,application/json,image/*,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200) or 200
        ctype = (resp.headers.get("Content-Type") or "").lower()
        return status, resp.read(), ctype


def _fetch_call(fetcher, url: str) -> tuple[int, bytes, str]:
    try:
        res = fetcher(url)
    except Exception as exc:
        return 0, b"", str(exc)
    if res is None:
        return 404, b"", ""
    if isinstance(res, tuple):
        if len(res) >= 3:
            status, body, ctype = int(res[0] or 200), res[1], str(res[2] or "")
        elif len(res) == 2:
            status, body, ctype = int(res[0] or 200), res[1], ""
        else:
            status, body, ctype = 200, res[0], ""
        raw = body.encode("utf-8") if isinstance(body, str) else (json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else bytes(body or b""))
        return status, raw, ctype
    if isinstance(res, bytes):
        return 200, res, ""
    if isinstance(res, str):
        return 200, res.encode("utf-8"), "text/plain"
    if isinstance(res, (dict, list)):
        return 200, json.dumps(res).encode("utf-8"), "application/json"
    return 0, b"", "unsupported fetcher return type"


def import_from_website(
    root: Path,
    url: str,
    fetcher=None,
    max_images: int = 80,
    download_images: bool = True,
) -> dict:
    """Scrape store website + /products.json, download product images into brand_brain/assets/, and update files."""
    root = Path(root)
    ensure_structure(root)
    base = _normalize_url(url)
    fetch_fn = fetcher or _default_fetcher

    errors: list[str] = []
    pages_fetched = 0
    html_blobs: list[str] = []
    detected_title = ""
    detected_desc = ""
    detected_hexes: list[str] = []
    products_out: list[dict] = []
    images_downloaded = 0
    products_with_images: set[str] = set()

    # 1. Try Shopify /products.json?limit=250
    pj_status, pj_bytes, pj_meta = _fetch_call(fetch_fn, f"{base}/products.json?limit=250")
    if pj_status == 200 and pj_bytes:
        try:
            pdata = json.loads(pj_bytes.decode("utf-8", errors="replace"))
            raw_products = pdata.get("products") if isinstance(pdata, dict) else None
            if isinstance(raw_products, list):
                pages_fetched += 1
                assets_dir = _assets_dir(root)
                for p in raw_products:
                    if not isinstance(p, dict):
                        continue
                    raw_title = strip_em_dashes(str(p.get("title") or "").strip())
                    if not raw_title or any(s in raw_title.lower() for s in SKIP_PRODUCT_SUBSTRINGS):
                        continue
                    title = _clean_product_folder_name(raw_title)
                    variants = p.get("variants") or []
                    price = ""
                    if variants and isinstance(variants[0], dict) and variants[0].get("price"):
                        price = str(variants[0]["price"]).strip()
                    handle = str(p.get("handle") or "").strip()
                    purl = f"{base}/products/{handle}" if handle else base
                    desc = strip_em_dashes(_strip_html(str(p.get("body_html") or "")))[:260]
                    ptype = strip_em_dashes(str(p.get("product_type") or "").strip())
                    imgs = p.get("images") or []
                    products_out.append({
                        "name": title,
                        "price": price,
                        "url": purl,
                        "what_it_is": desc or (f"{ptype} product" if ptype else title),
                        "product_type": ptype,
                        "image_urls": [img.get("src") for img in imgs if isinstance(img, dict) and img.get("src")],
                    })
                    if download_images and images_downloaded < max_images:
                        folder_name = _clean_product_folder_name(title)
                        folder = assets_dir / folder_name
                        for img in imgs:
                            if images_downloaded >= max_images:
                                break
                            src = img.get("src") if isinstance(img, dict) else None
                            if not src:
                                continue
                            pos = int(img.get("position") or (len(products_with_images) + 1))
                            img_url = urllib.parse.urljoin(base + "/", str(src))
                            img_name = Path(urllib.parse.urlparse(img_url).path).name or f"image_{pos}.jpg"
                            img_name = re.sub(r'[<>:"/\\|?*]+', "_", img_name)
                            if not Path(img_name).suffix:
                                img_name += ".jpg"
                            dest = folder / f"{pos:02d}_{img_name}"
                            st_i, raw_i, err_i = _fetch_call(fetch_fn, img_url)
                            if st_i == 200 and raw_i:
                                folder.mkdir(parents=True, exist_ok=True)
                                dest.write_bytes(raw_i)
                                if dest.stat().st_size > 0:
                                    images_downloaded += 1
                                    products_with_images.add(folder_name)
                                else:
                                    dest.unlink(missing_ok=True)
                            elif err_i:
                                errors.append(f"Image failed ({img_url}): {err_i}")
        except (ValueError, TypeError) as exc:
            errors.append(f"products.json parse error: {exc}")
    else:
        errors.append(f"products.json status {pj_status}" + (f" ({pj_meta})" if pj_meta else ""))

    # 2. Fetch homepage + key informational pages
    for path in ("", "/pages/about", "/about", "/collections/all", "/pages/faq", "/pages/reviews"):
        st, raw, err_m = _fetch_call(fetch_fn, f"{base}{path}")
        if st == 200 and raw:
            pages_fetched += 1
            txt = raw.decode("utf-8", errors="replace")
            html_blobs.append(txt)
            if not path:
                m_t = re.search(r"(?is)<title[^>]*>(.*?)</title>", txt)
                if m_t:
                    detected_title = strip_em_dashes(_html.unescape(m_t.group(1)).strip().split("|")[0].split(" - ")[0].strip())
                m_d = re.search(r'(?is)<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', txt)
                if m_d:
                    detected_desc = strip_em_dashes(_html.unescape(m_d.group(1)).strip())
                m_tc = re.search(r'(?is)<meta[^>]+name=["\']theme-color["\'][^>]+content=["\'](#[0-9a-fA-F]{3,8})["\']', txt)
                if m_tc:
                    detected_hexes.append(m_tc.group(1).upper())
            for hx in re.findall(r"#[0-9a-fA-F]{6}\b", txt):
                uh = hx.upper()
                if uh not in ("#FFFFFF", "#000000", "#FAFAFA") and uh not in detected_hexes:
                    detected_hexes.append(uh)
                if len(detected_hexes) >= 8:
                    break

            # Fallback og:image download when products.json yielded no images
            if download_images and not products_out and images_downloaded < max_images:
                og_m = re.search(r'(?is)<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', txt)
                if og_m:
                    img_url = urllib.parse.urljoin(base + "/", og_m.group(1).strip())
                    st_i, raw_i, _ = _fetch_call(fetch_fn, img_url)
                    if st_i == 200 and raw_i:
                        folder = _assets_dir(root) / "Website"
                        folder.mkdir(parents=True, exist_ok=True)
                        fname = Path(urllib.parse.urlparse(img_url).path).name or "og_image.jpg"
                        fname = re.sub(r'[<>:"/\\|?*]+', "_", fname)
                        (folder / f"01_{fname}").write_bytes(raw_i)
                        images_downloaded += 1
        elif err_m:
            errors.append(f"{path or '/'}: {err_m}")

    if pages_fetched == 0:
        return {
            "ok": False,
            "blocked": True,
            "url": base,
            "pages_fetched": 0,
            "products_found": 0,
            "images_downloaded": 0,
            "colors_found": [],
            "errors": errors,
        }

    today = date.today().isoformat()
    gl = parse_brand_guidelines(root)
    brand_name = detected_title or gl["brand_name"] or Path(root).name

    # Update or create products-and-positioning.md cleanly without em dashes
    prod_path = _bb_dir(root) / "products-and-positioning.md"
    if products_out:
        if not prod_path.is_file() or not prod_path.read_text(encoding="utf-8", errors="replace").strip():
            prices_num = []
            for p in products_out:
                try:
                    prices_num.append(float(re.sub(r"[^\d.]", "", p["price"])))
                except (ValueError, TypeError):
                    pass
            pr_range = f"{min(prices_num):.0f} to {max(prices_num):.0f}" if prices_num else "See catalog"
            hero = products_out[0]["name"]
            entry_p = products_out[-1]["name"]
            md_lines = [
                f"# Products & Positioning: {brand_name}",
                "",
                f"> Last updated: {today}",
                "",
                "---",
                "",
                "## Pricing Summary",
                "",
                "| Metric | Value |",
                "|--------|-------|",
                f"| Price range | {pr_range} |",
                "| Positioning tier | Direct-to-consumer |",
                f"| Entry product | {entry_p} |",
                f"| Hero product | {hero} |",
                f"| Catalog size | {len(products_out)} products scraped |",
                "",
                "---",
                "",
                "## Product Catalog",
                "",
            ]
            for p in products_out[:80]:
                md_lines.extend([
                    f"### {p['name']}",
                    f"- **Price**: {p['price'] or 'See website'}",
                    f"- **URL**: {p['url']}",
                    f"- **What it is**: {p['what_it_is']}",
                    "- **Who buys it**: Core store customers",
                    "- **Core benefit**: Primary functional and emotional value from store copy",
                    f"- **Positioning angle**: Lead with {p['name']}",
                    "",
                ])
            md_lines.extend(["---", "", "## Best Sellers", "", f"1. {hero}: primary featured catalog item", ""])
            prod_path.write_text(strip_em_dashes("\n".join(md_lines)), encoding="utf-8")
        else:
            # Append newly discovered products not already present
            cur_prod = prod_path.read_text(encoding="utf-8", errors="replace")
            cur_low = cur_prod.lower()
            new_blocks: list[str] = []
            for p in products_out[:50]:
                if p["name"].lower() not in cur_low:
                    new_blocks.extend([
                        f"### {p['name']}",
                        f"- **Price**: {p['price'] or 'See website'}",
                        f"- **URL**: {p['url']}",
                        f"- **What it is**: {p['what_it_is']}",
                        "",
                    ])
            if new_blocks:
                cur_prod = _update_last_updated(cur_prod, today).rstrip() + "\n\n" + "\n".join(new_blocks)
                prod_path.write_text(strip_em_dashes(cur_prod.rstrip() + "\n"), encoding="utf-8")

    # Update or create brand-guidelines.md if missing, or upgrade generic/myshopify Website URL
    bg_path = _bb_dir(root) / "brand-guidelines.md"
    if bg_path.is_file() and bg_path.read_text(encoding="utf-8", errors="replace").strip():
        cur_bg = bg_path.read_text(encoding="utf-8", errors="replace")
        if "myshopify.com" not in base.lower():
            updated_bg = re.sub(
                r"(?im)^(-\s*\*\*Website\*\*:\s*)(?:Not set|https?://[^\s]*myshopify\.com[^\s]*)\s*$",
                rf"\g<1>{base}",
                cur_bg,
            )
            if updated_bg != cur_bg:
                bg_path.write_text(strip_em_dashes(_update_last_updated(updated_bg, today)), encoding="utf-8")
    else:
        pal_rows = "\n".join(f"| Brand Color {i+1} | {hx} | Extracted from storefront CSS |" for i, hx in enumerate(detected_hexes[:5]))
        if not pal_rows:
            pal_rows = "| Primary | #111318 | Brand primary |"
        bg_txt = (
            f"# Brand Guidelines: {brand_name}\n\n"
            f"> Last updated: {today}\n\n"
            "---\n\n"
            "## Brand Overview\n\n"
            f"- **Brand Story**: {detected_desc or f'{brand_name} storefront.'}\n"
            f"- **Website**: {base}\n\n"
            "---\n\n"
            "## Brand Voice & Tone\n\n"
            "- **Personality**: Clear, trustworthy, direct\n\n"
            "### Voice Do's\n- Lead with concrete product specifics from storefront copy\n\n"
            "### Voice Don'ts\n- Never use em dashes\n\n"
            "---\n\n"
            "## Visual Identity\n\n"
            "### Color Palette\n"
            "| Color | Hex | Role |\n"
            "|-------|-----|------|\n"
            f"{pal_rows}\n\n"
            "---\n\n"
            "## Unique Selling Propositions\n\n"
            "1. Storefront positioning verified from live site\n\n"
            "---\n\n"
            "## Brand Guardrails\n\n"
            "- **Never use em dashes** in any copy written for this brand.\n\n"
            "---\n\n"
            "## Key Phrases & Taglines\n\n"
            f'- "{detected_desc or brand_name}"\n'
        )
        bg_path.write_text(strip_em_dashes(bg_txt), encoding="utf-8")

    log_recent_change(
        root,
        "Website Scrape",
        f"Imported {len(products_out)} products and {images_downloaded} images from {base}",
    )

    return {
        "ok": True,
        "blocked": False,
        "url": base,
        "brand_name": brand_name,
        "pages_fetched": pages_fetched,
        "products_found": len(products_out),
        "images_downloaded": images_downloaded,
        "product_folders_updated": len(products_with_images),
        "colors_found": detected_hexes,
        "errors": errors,
    }


# ------------------------------------------------------------------ Bootstrap from legacy / external sources

def _read_legacy_files(bb: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not bb.is_dir():
        return out
    for p in sorted(bb.iterdir()):
        if p.is_file() and LEGACY_FILE_RE.fullmatch(p.name):
            out[p.name] = p.read_text(encoding="utf-8", errors="replace")
    return out


def _copy_assets_tree(src_assets: Path, dst_assets: Path) -> int:
    if not src_assets.is_dir():
        return 0
    copied = 0
    dst_assets.mkdir(parents=True, exist_ok=True)
    for item in src_assets.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(src_assets)
        target = dst_assets / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.stat().st_size != item.stat().st_size:
            shutil.copy2(item, target)
            copied += 1
    return copied


def _extract_legacy_bullet_lines(md: str, max_lines: int = 30) -> list[str]:
    out: list[str] = []
    for raw in str(md or "").splitlines():
        ln = raw.strip()
        if re.match(r"^(?:[-*]|\d+\.)\s+", ln):
            cleaned = re.sub(r"^(?:[-*]|\d+\.)\s+", "", ln).strip()
            if cleaned and not cleaned.startswith("<!--"):
                out.append(strip_em_dashes(cleaned))
        if len(out) >= max_lines:
            break
    return out


def _legacy_table_rows(md: str) -> list[dict[str, str]]:
    """Collect rows from all markdown pipe tables in a legacy doc."""
    lines = [ln.strip() for ln in str(md or "").splitlines() if ln.strip()]
    tables: list[list[str]] = []
    cur: list[str] = []
    for ln in lines:
        if ln.startswith("|") and ln.endswith("|"):
            cur.append(ln)
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    all_rows: list[dict[str, str]] = []
    for tbl in tables:
        all_rows.extend(_parse_md_table("\n".join(tbl)))
    return all_rows


def _synthesize_from_legacy(root: Path, legacy: dict[str, str], bb_json: dict, theme_json: dict) -> dict[str, str]:
    """Synthesize all 9 canonical files cleanly from 00..13*.md, brand_brain.json, and brand_theme.json."""
    today = date.today().isoformat()
    ident = bb_json.get("identity") or {}
    econ = bb_json.get("economics") or {}
    catalog_cfg = bb_json.get("catalog") or {}
    creative_cfg = bb_json.get("creative") or {}
    guard_cfg = bb_json.get("guardrails") or {}

    brand_name = str(ident.get("name") or theme_json.get("name") or Path(root).name).strip()
    dom = str(ident.get("store_domain") or "").strip()
    store_url = dom if dom.startswith("http") else (f"https://{dom}" if dom else "")
    category = str(ident.get("category") or "Direct-to-consumer").strip()

    f01 = legacy.get("01_identity.md", "")
    f02 = legacy.get("02_products.md", "")
    f03 = legacy.get("03_customers.md", "")
    f04 = legacy.get("04_voice.md", "")
    f05 = legacy.get("05_offers_and_calendar.md", "")
    f06 = legacy.get("06_proof.md", "")
    f07 = legacy.get("07_design.md", "")
    f08 = legacy.get("08_competitors.md", "")
    f09 = legacy.get("09_economics.md", "")
    f11 = legacy.get("11_ad_copy_history.md", "")
    f12 = legacy.get("12_learnings.md", "")
    f13 = legacy.get("13_open_questions.md", "")

    # Extract narrative paragraph from 01_identity.md
    s01 = _split_h2_sections(f01)
    story = _find_section(s01, "In one paragraph", "Brand Story", "Who") or f"{brand_name} ({category})."
    story = " ".join(ln.strip() for ln in story.splitlines() if ln.strip() and not ln.strip().startswith("#"))
    usps = _extract_bullets(_find_section(s01, "What makes it different")) or [
        f"Clear positioning in {category}",
    ]
    phrases = _extract_bullets(_find_section(s01, "Positioning in the brand")) + _extract_bullets(_find_section(_split_h2_sections(f04), "Lines and ideas"))
    phrases = [p for p in phrases if not _is_placeholder(p)][:10]

    # Voice & Guardrails from 04_voice.md + brand_brain.json
    s04 = _split_h2_sections(f04)
    voice_dos = _extract_bullets(_find_section(s04, "How the brand sounds", "Lines and ideas"))[:6]
    voice_donts = _extract_bullets(_find_section(s04, "Words to avoid", "Banned claims"))[:8]
    if not voice_dos:
        voice_dos = [str(x) for x in (creative_cfg.get("must_use") or [])] or ["Write clearly and concretely in the brand voice."]
    if not voice_donts:
        voice_donts = [f"Never claim: {x}" for x in (creative_cfg.get("banned_claims") or [])] or ["Avoid unverified claims."]
    voice_personality = str(creative_cfg.get("voice") or "Calm, clear, evidence-led")

    # Colors & Typography from 07_design.md + brand_theme.json
    s07 = _split_h2_sections(f07)
    colors: list[tuple[str, str, str]] = []
    for r in _parse_md_table(_find_section(s07, "Colours", "Colors")):
        hx = (r.get("Hex") or "").strip()
        nm = (r.get("Name") or r.get("Role") or "").strip()
        rl = (r.get("Role") or "").strip()
        if "#" in hx:
            m_hx = re.search(r"#[0-9a-fA-F]{3,8}", hx)
            if m_hx:
                colors.append((nm or m_hx.group(0), m_hx.group(0).upper(), rl or "Brand color"))
    if not colors and theme_json:
        ff = theme_json.get("found_from") or {}
        for k, label in (("accent", "Primary Accent"), ("deep", "Brand Highlight"), ("ink", "Ink"), ("page", "Background")):
            if theme_json.get(k):
                colors.append((label, str(theme_json[k]).upper(), str(ff.get(k) or label)))
    if not colors:
        colors = [("Primary", "#111318", "Primary brand color")]

    type_lines = _extract_bullets(_find_section(s07, "Type", "Typography"))
    photo_lines = _extract_bullets(_find_section(s07, "Photography", "What good creative"))

    guardrails_lines = []
    for c in creative_cfg.get("banned_claims") or []:
        guardrails_lines.append(f"- **Never say**: {c}")
    for m in creative_cfg.get("must_use") or []:
        guardrails_lines.append(f"- **Always**: {m}")
    for r in guard_cfg.get("owner_rules") or []:
        guardrails_lines.append(f"- **Rule**: {r}")
    if not any("em dash" in g.lower() for g in guardrails_lines):
        guardrails_lines.append("- **Never use em dashes** in any copy written for this brand. Use commas, periods, or hyphens.")

    # 1. README.md
    readme_md = (
        f"# {brand_name} Brand Brain\n\n"
        f"> Last updated: {today}\n"
        "> Built with AI Blocks Central Living Brand Brain\n\n"
        "This folder is the brand's permanent knowledge base.\n\n"
        "## Files in This Folder\n\n"
        "| File | What It Contains | When to Load It |\n"
        "|------|-----------------|-----------------|\n"
        "| `brand-guidelines.md` | Brand story, voice, tone, colors, fonts, USPs, guardrails | Always |\n"
        "| `products-and-positioning.md` | Product catalog, pricing, best sellers, offers | Product copy, LPs, ads |\n"
        "| `customer-avatars.md` | Ranked buyer personas, objections, hooks | Customer-facing copy |\n"
        "| `competitors.md` | Competitive landscape and differentiation gaps | Strategy and positioning |\n"
        "| `brain.md` | Brand Diagnosis, key decisions, learnings, open questions | Always |\n"
        "| `recent-changes.md` | Chronological freshness log (newest at top) | Read first every session |\n"
        "| `winning-ads.md` | Winning formats, hooks, ROAS/spend takeaways | Ad generation |\n"
        "| `assets/` | Product gallery images organized by product | Creative generation |\n"
        "| `.claude/CLAUDE.md` | Auto-context and session update protocol | Coding and AI sessions |\n\n"
        "Always load `recent-changes.md` and `brain.md` first.\n"
    )

    # 2. brand-guidelines.md
    color_rows = "\n".join(f"| {nm} | {hx} | {rl} |" for nm, hx, rl in colors)
    bg_md = "\n".join([
        f"# Brand Guidelines: {brand_name}",
        "",
        f"> Last updated: {today}",
        "",
        "---",
        "",
        "## Brand Overview",
        "",
        f"- **Brand Story**: {story}",
        f"- **Mission**: Serve customers in {category} with clarity, verified craft, and honest claims.",
        f"- **Elevator Pitch**: {story}",
        "- **Brand Promise**: Honest product positioning backed by brand guidelines and verified specs.",
        f"- **Category**: {category}",
        f"- **Website**: {store_url or 'Not set'}",
        "",
        "---",
        "",
        "## Brand Voice & Tone",
        "",
        f"- **Personality**: {voice_personality}",
        "- **Writes like**: A knowledgeable, candid specialist explaining clearly without hype",
        "",
        "### Voice Do's",
        *[f"- {d}" for d in voice_dos],
        "",
        "### Voice Don'ts",
        *[f"- {d}" for d in voice_donts],
        "- Never use em dashes",
        "",
        "### Tone by Context",
        "| Context | Tone |",
        "|---------|------|",
        "| Website headlines | Clear, direct, benefit-led |",
        "| Product descriptions | Specific, structured, honest about scope |",
        "| Customer support | Helpful, factual, solution-oriented |",
        "| Ads | Problem-aware hook, concrete proof, clear call to action |",
        "",
        "---",
        "",
        "## Visual Identity",
        "",
        "### Color Palette",
        "| Color | Hex | Role |",
        "|-------|-----|------|",
        color_rows,
        "",
        "### Typography",
        f"- **Headings**: {theme_json.get('heading_font') or (type_lines[0] if type_lines else 'Inter Display')}",
        f"- **Body**: {theme_json.get('body_font') or (type_lines[1] if len(type_lines) > 1 else 'Inter')}",
        "",
        "### Photography & Imagery Style",
        *([f"- {p}" for p in photo_lines[:5]] or ["- Clean, realistic product photography showing scale and detail."]),
        "",
        "---",
        "",
        "## Unique Selling Propositions",
        "",
        *[f"{i+1}. {u}" for i, u in enumerate(usps)],
        "",
        "---",
        "",
        "## Target Audience Summary",
        "",
        f"Primary buyers in {category}. Full persona profiles and objections live in `customer-avatars.md`.",
        "",
        "---",
        "",
        "## Brand Guardrails",
        "",
        *guardrails_lines,
        "",
        "---",
        "",
        "## Key Phrases & Taglines",
        "",
        *([f'- "{p.strip(chr(34))}"' for p in phrases] or [f'- "{brand_name}"']),
        "",
    ])

    # 3. products-and-positioning.md
    s02 = _split_h2_sections(f02)
    hero_skus = catalog_cfg.get("hero_skus") or []
    hero_product = str(hero_skus[0]).strip() if hero_skus else ""
    price_rows = _parse_md_table(_find_section(s02, "Prices"))
    best_rows = _parse_md_table(_find_section(s02, "Best sellers"))
    aov_rows = _parse_md_table(_find_section(s02, "Average order value"))
    if not hero_product and best_rows:
        first_vals = list(best_rows[0].values())
        hero_product = first_vals[0] if first_vals else "Hero Product"
    if not hero_product:
        hero_product = f"{brand_name} Core Product"

    price_vals = [r.get("Price now") or r.get("Price") or "" for r in price_rows if (r.get("Price now") or r.get("Price"))]
    price_range = f"{price_vals[-1]} to {price_vals[0]}" if len(price_vals) >= 2 else (price_vals[0] if price_vals else "See product catalog")
    est_aov = next((r.get("Value", "") for r in aov_rows if r.get("Value")), "") or str(ident.get("aov_tier") or "See warehouse")

    catalog_blocks: list[str] = []
    if price_rows:
        for r in price_rows:
            pname = (r.get("Product") or "").strip()
            if not pname:
                continue
            pprice = (r.get("Price now") or r.get("Price") or "").strip()
            catalog_blocks.extend([
                f"### {pname}",
                f"- **Price**: {pprice or 'See store'}",
                f"- **URL**: {store_url or 'Storefront'}",
                f"- **What it is**: {pname} ({r.get('Earlier') or 'Core catalog item'})",
                f"- **Who buys it**: Core customers of {brand_name}",
                f"- **Core benefit**: Solves primary category use case for {brand_name} buyers",
                "- **Positioning angle**: Lead with concrete specs and clear fit",
                "",
            ])
    else:
        for sku in (hero_skus + (catalog_cfg.get("gateway_skus") or [])) or [hero_product]:
            catalog_blocks.extend([
                f"### {sku}",
                "- **Price**: See store pricing",
                f"- **URL**: {store_url or 'Storefront'}",
                f"- **What it is**: {sku}",
                "- **Who buys it**: Core store buyers",
                "- **Core benefit**: Primary product benefit",
                "- **Positioning angle**: Hero positioning",
                "",
            ])

    best_bullets = []
    for idx, r in enumerate(best_rows[:6], start=1):
        vals = list(r.values())
        if vals:
            best_bullets.append(f"{idx}. **{vals[0]}**: {vals[1] if len(vals) > 1 else 'Top seller'}")
    if not best_bullets:
        best_bullets = [f"1. **{hero_product}**: Primary acquisition hero"]

    s05 = _split_h2_sections(f05)
    offer_bullets = _extract_bullets(_find_section(s05, "Offer rules")) or ["No active sale logged beyond standing store terms."]

    prod_md = "\n".join([
        f"# Products & Positioning: {brand_name}",
        "",
        f"> Last updated: {today}",
        "",
        "---",
        "",
        "## Pricing Summary",
        "",
        "| Metric | Value |",
        "|--------|-------|",
        f"| Price range | {price_range} |",
        f"| Positioning tier | {ident.get('aov_tier') or 'Mid-premium'} |",
        f"| Entry product | {price_rows[-1].get('Product') if price_rows else hero_product} |",
        f"| Hero product | {hero_product} |",
        f"| Estimated AOV | {est_aov} |",
        "",
        "---",
        "",
        "## Product Catalog",
        "",
        *catalog_blocks,
        "---",
        "",
        "## Best Sellers",
        "",
        *best_bullets,
        "",
        "---",
        "",
        "## Bundles & Offers",
        "",
        *[f"- {o}" for o in offer_bullets],
        "",
    ])

    # 4. customer-avatars.md (strict grounding honesty: never fabricate quotes!)
    s03 = _split_h2_sections(f03)
    has_own_reviews = not bool(re.search(r"none from .* buyers yet|none collected|no proof exists yet", f06 + "\n" + f03 + "\n" + f04, re.I))
    verified_quotes = [
        q for q in re.findall(r'^[-*]\s+("[^"]{12,}"\s*\([^)]+\))', f03 + "\n" + f06, re.M)
    ]

    personas_cfg = creative_cfg.get("personas") or []
    # Extract personas from 03_customers.md `### 1. ...` or fallback to brand_brain.json personas
    p_sec = _find_section(s03, "Personas")
    p_h3 = _split_h3_sections(p_sec)
    parsed_p_list: list[tuple[str, str, str]] = []
    for h3k, h3b in p_h3.items():
        clean_h = re.sub(r"^\d+\.\s*", "", h3k).strip()
        if "(" in clean_h:
            nm, rest = clean_h.split("(", 1)
            role = rest.rstrip(")").strip()
            nm = nm.strip()
        else:
            nm, role = clean_h, "Primary buyer segment"
        if "adjacent" in nm.lower():
            continue
        parsed_p_list.append((nm, role, h3b))
    if not parsed_p_list and personas_cfg:
        for p in personas_cfg:
            parsed_p_list.append((str(p.get("name") or "Core Buyer"), str(p.get("description") or ""), ""))
    if not parsed_p_list:
        parsed_p_list = [("Core Buyer", "Primary customer segment", "")]

    worries_lines = _extract_bullets(_find_section(s03, "Why they buy"))
    main_worries_raw = _find_section(s03, "Main worries")
    main_worries = re.findall(r'"([^"]+)"', main_worries_raw)[:4]

    av_blocks: list[str] = []
    summary_tbl = ["| Rank | Avatar | Approx. share | Emotional intensity |", "|------|--------|---------------|---------------------|"]
    total_p = len(parsed_p_list)
    default_shares = [60, 40] if total_p == 2 else ([50, 30, 20] if total_p == 3 else [100])
    for idx, (pname, prole, pbody) in enumerate(parsed_p_list):
        share = default_shares[idx] if idx < len(default_shares) else round(100 / total_p)
        intensity = "high" if idx == 0 else "medium"
        summary_tbl.append(f"| {idx+1} | {pname} | {share}% | {intensity.title()} |")
        kv = _parse_kv_bullets(pbody)
        who_txt = kv.get("Who", "Urban online shoppers")
        wants_txt = kv.get("Wants", "Reliable solution without guesswork")
        fears_txt = kv.get("Fears", "Product underperforming or wasting money")

        if has_own_reviews and len(verified_quotes) >= 2:
            grounded_lines = [f"- {q}" for q in verified_quotes[:3]]
        else:
            grounded_lines = [
                "> Inferred from pre-launch research, site copy, and category reviews. Not yet grounded in verified own-brand customer reviews. Validate by pulling reviews (see brain.md Open Questions)."
            ]

        obj_rows = [f'| "{w}" | Answer directly with verified product specs and transparent policy |' for w in (main_worries[:3] or ["Will this actually hold up?", "Is the price worth it?"])]

        av_blocks.extend([
            f'## Avatar {idx+1}: "{pname}"',
            f"*{prole or 'Primary buyer segment'}*",
            f"*Represents approximately {share}% of the customer base | Emotional intensity: {intensity}*",
            "",
            "### Grounded In (customer evidence)",
            *grounded_lines,
            "",
            "### Who They Are",
            "- **Age**: 25 to 40",
            f"- **Profile**: {who_txt}",
            "",
            "### What They Care About",
            "- **Values**: Clarity, quality, honest expectations",
            f"- **Aspirations**: {wants_txt}",
            "",
            "### Why They Buy This Product",
            f"- **Primary pain point**: {fears_txt}",
            f"- **Secondary pain point**: {worries_lines[0] if worries_lines else 'Category overwhelm and uncertainty'}",
            "- **Emotional driver**: Confidence and calm readiness",
            "",
            "### What Almost Stops Them",
            "| Objection | What overcomes it |",
            "|-----------|------------------|",
            *obj_rows,
            "",
            "### How to Talk to This Person",
            f"- **Tone**: {voice_personality}",
            f"- **Hooks that work**: {phrases[0] if phrases else 'Clear problem-solution proof'}",
            "- **Hooks to avoid**: Hype, unverified absolutes, em dashes",
            "",
            "---",
            "",
        ])

    avatars_md = "\n".join([
        f"# Customer Avatars: {brand_name}",
        "",
        f"> Last updated: {today}",
        "",
        "---",
        "",
        "## How These Were Built",
        "",
        *summary_tbl,
        "",
        "---",
        "",
        *av_blocks,
    ])

    # 5. competitors.md
    s08 = _split_h2_sections(f08)
    comp_rows = _parse_md_table(_find_section(s08, "Who the brand competes with"))
    comp_diff = _extract_bullets(_find_section(s08, "How ")) or usps[:3]
    comp_gaps = _extract_bullets(_find_section(s08, "Gaps")) or ["Clear, honest positioning without category clutter."]

    comp_tbl = ["| Competitor | URL | Positioning | Price Range | What They Do Well | Gap We Can Own |", "|-----------|-----|-------------|-------------|-------------------|----------------|"]
    for r in comp_rows:
        vals = list(r.values())
        nm = r.get("Brand / listing") or r.get("Competitor") or (vals[0] if vals else "")
        ch = r.get("Channel") or r.get("URL") or "-"
        what = r.get("What it is") or r.get("Positioning") or "-"
        pr = r.get("Visible price (Jul 2026)") or r.get("Price Range") or "-"
        if nm:
            comp_tbl.append(f"| {_escape_cell(nm)} | {_escape_cell(ch)} | {_escape_cell(what)} | {_escape_cell(pr)} | Category baseline | {comp_diff[0] if comp_diff else 'Better clarity and trust'} |")
    if len(comp_tbl) == 2:
        comp_tbl.append("| Market alternatives | Marketplace | Low-price generic options | Budget | Low entry price | Verified quality and focused scope |")

    comp_md = "\n".join([
        f"# Competitors: {brand_name}",
        "",
        f"> Last updated: {today}",
        "",
        "## Competitive Landscape",
        "",
        *comp_tbl,
        "",
        "---",
        "",
        "## Differentiation Summary",
        "",
        *[f"{i+1}. {d}" for i, d in enumerate(comp_diff[:5])],
        "",
        "---",
        "",
        "## Gaps Worth Owning",
        "",
        *[f"- {g}" for g in comp_gaps[:5]],
        "",
        "---",
        "",
        "## Competitor Ads & Messaging",
        "",
        "| Competitor | Angle They're Pushing | Hook Type | Weakness in Their Approach |",
        "|-----------|----------------------|-----------|---------------------------|",
        "",
    ])

    # 6. brain.md
    learn_lines = _extract_legacy_bullet_lines(f12, max_lines=30)
    works_init = [l for l in learn_lines if "best" in l.lower() or "roas" in l.lower() or "orders" in l.lower()][:8]
    avoid_init = [l for l in learn_lines if "worst" in l.lower() or "over-funded" in l.lower() or "lost money" in l.lower()][:6]
    if not avoid_init:
        avoid_init = [f"Never claim: {c}" for c in (creative_cfg.get("banned_claims") or [])[:4]]
    avoid_init.append("Em dashes in any copy.")

    oq_rows = _legacy_table_rows(f13)
    oq_list = [f"{r.get('Question')} ({r.get('Why it matters')})" for r in oq_rows if r.get("Question")][:10]
    if not oq_list:
        oq_list = _extract_legacy_bullet_lines(f13, max_lines=10)
    if not has_own_reviews:
        for pname, _, _ in parsed_p_list:
            oq_list.append(f"Avatar '{pname}' is inferred from site copy and pre-launch research, not customer reviews. Validate by pulling reviews.")

    decisions_rows = [
        f"| {today} | Brand brain synthesized from existing 00..13 modules, brand_brain.json, and warehouse | Phase 1 Living Brand Brain migration |",
        f"| {today} | Hero product anchored as {hero_product} | Matches catalog.hero_skus and order mix |",
    ]
    if econ.get("margin_mode"):
        decisions_rows.append(f"| {today} | Margin mode is {econ['margin_mode']} (target ROAS {econ.get('target_roas') or 'break-even'}) | Matches brand_brain.json economics |")

    first_p = parsed_p_list[0][0]
    first_sh = default_shares[0] if default_shares else 50
    diag_sentence = (
        f"{brand_name} anchors acquisition on {hero_product}, speaking to {first_p} who needs clear, "
        "proof-backed specificity rather than generic category claims. "
        "Sharpening creative around real product mechanics, customer proof, and break-even economics unlocks profitable scale."
    )

    brain_md = "\n".join([
        f"# {brand_name} Brain",
        "",
        "> This is a living document. Update it after every meaningful decision, learning, or insight.",
        f"> Last updated: {today}",
        "",
        "---",
        "",
        "## About This Brand",
        "",
        story,
        "",
        "---",
        "",
        "## Brand Diagnosis",
        "",
        "> The 1-2 sentence anchor for all creative strategy.",
        "",
        diag_sentence,
        "",
        "- **Market awareness level**: Problem Aware to Solution Aware for cold audiences; Most Aware for repeat buyers",
        f"- **Highest-intensity persona**: {first_p} ({first_sh}%, high)",
        f"- **Biggest opportunity**: Replace generic awareness ads with proof-led {hero_product} creative aligned to {first_p}",
        "",
        "---",
        "",
        "## Key Decisions",
        "",
        "| Date | Decision | Why |",
        "|------|----------|-----|",
        *decisions_rows,
        "",
        "---",
        "",
        "## What We Know Works",
        "",
        *([f"- {w}" for w in works_init] or [f"- Core hero focus: {hero_product}"]),
        "",
        "---",
        "",
        "## Open Questions",
        "",
        *([f"- {q}" for q in oq_list] or ["- Collect first batch of post-purchase customer reviews."]),
        "",
        "---",
        "",
        "## Ideas to Explore",
        "",
        *([f"- {l}" for l in _extract_legacy_bullet_lines(f11, max_lines=6)] or [f"- Test problem-aware UGC and comparison creative for {hero_product}"]),
        "",
        "---",
        "",
        "## What to Avoid",
        "",
        *[f"- {a}" for a in avoid_init],
        "",
        "---",
        "",
        "## Product Notes",
        "",
        *([f"- {n}" for n in _extract_legacy_bullet_lines(f09, max_lines=6)] or [f"- Currency: {ident.get('currency') or 'INR'}, Market: {ident.get('market') or 'india_prepaid'}"]),
        "",
    ])

    # 7. recent-changes.md
    rc_md = _default_recent_changes(brand_name, store_url)

    # 8. winning-ads.md
    wa_md = "\n".join([
        f"# Winning Ads: {brand_name}",
        "",
        f"> Last updated: {today}",
        "> Populated from existing ad copy history and warehouse performance.",
        "",
        "---",
        "",
        "## Summary",
        "",
        "| Ad / Angle | Format | Performance | Takeaway |",
        "|------------|--------|-------------|----------|",
        *[f"| {_escape_cell(l[:60])} | Historical | See warehouse | Extracted from legacy learnings |" for l in works_init[:4]],
        "",
    ])

    # 9. .claude/CLAUDE.md
    claude_md = "\n".join([
        f"# {brand_name}: Claude Instructions",
        "",
        f"> Brand brain built on {today}",
        f"> Website: {store_url or 'Not configured'}",
        "",
        "---",
        "",
        "## What This Brand Does",
        "",
        story,
        "",
        "---",
        "",
        "## Files in This Folder: Read These First",
        "",
        "| File | What's in It | Priority |",
        "|------|-------------|----------|",
        "| `recent-changes.md` | Latest launches, promos, changes | **Read first every session** |",
        "| `brain.md` | Brand diagnosis, decisions, learnings, open questions | **Always load** |",
        "| `brand-guidelines.md` | Voice, tone, colors, fonts, USPs, guardrails | Always load |",
        "| `products-and-positioning.md` | Catalog, pricing, positioning angles | Product & copy work |",
        "| `customer-avatars.md` | Ranked personas, objections, hooks | Customer-facing copy |",
        "| `competitors.md` | Competitor landscape and gaps | Strategy work |",
        "| `winning-ads.md` | Proven ad formats, hooks, angles | Ad generation |",
        "| `assets/` | Product images per product folder | Creative generation |",
        "",
        "**Rule:** Always read `recent-changes.md` and `brain.md` before giving any advice.",
        "",
        "---",
        "",
        "## Guardrails",
        "",
        *guardrails_lines,
        "",
    ])

    return {
        "README.md": strip_em_dashes(readme_md),
        "brand-guidelines.md": strip_em_dashes(bg_md),
        "products-and-positioning.md": strip_em_dashes(prod_md),
        "customer-avatars.md": strip_em_dashes(avatars_md),
        "competitors.md": strip_em_dashes(comp_md),
        "brain.md": strip_em_dashes(brain_md),
        "recent-changes.md": strip_em_dashes(rc_md),
        "winning-ads.md": strip_em_dashes(wa_md),
        ".claude/CLAUDE.md": strip_em_dashes(claude_md),
    }


def _merge_incremental_repo_updates(root: Path, bb: Path, legacy: dict[str, str], bb_json: dict) -> list[str]:
    """Merge newer repo-level updates (e.g., updated 05_offers_and_calendar.md, 09_economics.md, 12_learnings.md) cleanly."""
    merged_notes: list[str] = []
    econ = bb_json.get("economics") or {}
    updated_at = str(bb_json.get("updated_at") or "")[:10]

    if econ.get("target_roas") and econ.get("margin_mode"):
        append_learning(
            root,
            "Key Decisions",
            f"Economics synced from brand_brain.json: {econ['margin_mode']}, target ROAS {econ['target_roas']}",
            why=f"Updated {updated_at or 'in workspace config'}",
            entry_date=updated_at or None,
        )
        merged_notes.append("Synced brand_brain.json economics")

    f12 = legacy.get("12_learnings.md", "")
    if f12:
        for line in _extract_legacy_bullet_lines(f12, max_lines=40):
            low = line.lower()
            if any(k in low for k in ("store gross profit", "break-even", "lifted meta roas", "best lifetime earners")):
                append_learning(root, "What We Know Works", line)
            elif any(k in low for k in ("over-funded", "did not lift", "worst lifetime", "slow kills")):
                append_learning(root, "What to Avoid", line)
            elif line.startswith("[owner]"):
                append_learning(root, "Key Decisions", line, why="Owner expert correction")
        merged_notes.append("Merged 12_learnings.md warehouse insights")

    f05 = legacy.get("05_offers_and_calendar.md", "")
    if f05:
        nov_offers = []
        for r in _legacy_table_rows(f05):
            ev = r.get("Event") or r.get("Event (usual timing)") or ""
            offer = r.get("Offer") or ""
            yr = r.get("Year") or ""
            dates_col = r.get("Dates") or ""
            if "2026" in yr and ev and offer and "not seen" not in offer.lower():
                if any(m in (dates_col + " " + ev).lower() for m in ("oct", "nov", "dec", "diwali", "dhanteras", "black friday")):
                    nov_offers.append(f"{ev} ({dates_col}): {offer}")
        if nov_offers:
            log_recent_change(
                root,
                "Promo Update",
                "; ".join(nov_offers[:4]),
                entry_date=updated_at or "2026-11-20",
            )
            merged_notes.append("Merged 05_offers_and_calendar.md Q4 2026 promo history")

    return merged_notes


def bootstrap_from_existing(root: Path, extra_source_dir: Path | None = None) -> dict:
    """Synthesize/merge canonical 9 files + assets from legacy 00..13*.md, JSONs, warehouse, and optional external dir.

    Preserves legacy numbered files intact while populating all 9 canonical files with 0 em dashes.
    """
    root = Path(root)
    bb = ensure_structure(root)
    legacy = _read_legacy_files(bb)
    bb_json = _read_brand_json(root)
    theme_json = _read_theme_json(root)

    copied_assets = 0
    used_external = False

    ext = Path(extra_source_dir) if extra_source_dir else None
    if ext and ext.is_dir():
        # Copy all canonical files present in extra_source_dir, stripping em dashes
        for fname in CANONICAL_FILES:
            src_f = ext / fname
            if src_f.is_file():
                used_external = True
                raw = src_f.read_text(encoding="utf-8", errors="replace")
                dst_f = bb / fname
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                dst_f.write_text(strip_em_dashes(raw), encoding="utf-8")
        copied_assets += _copy_assets_tree(ext / "assets", bb / "assets")

    # Fill any remaining missing canonical files via legacy synthesis
    synth = _synthesize_from_legacy(root, legacy, bb_json, theme_json)
    for fname in CANONICAL_FILES:
        dst_f = bb / fname
        if not dst_f.is_file() or not dst_f.read_text(encoding="utf-8", errors="replace").strip():
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            dst_f.write_text(strip_em_dashes(synth[fname]), encoding="utf-8")

    # Merge incremental Nov/Dec updates from repo's own brand_brain.json + 05/12 legacy files
    merged_notes = _merge_incremental_repo_updates(root, bb, legacy, bb_json)

    # Sync warehouse Meta winners/losers safely (if warehouse or meta/ CSVs exist)
    meta_sync = sync_meta_winners(root)

    # Ensure zero em dashes across all 9 canonical files after all merges
    for fname in CANONICAL_FILES:
        fp = bb / fname
        if fp.is_file():
            txt = fp.read_text(encoding="utf-8", errors="replace")
            clean = strip_em_dashes(txt)
            if clean != txt:
                fp.write_text(clean, encoding="utf-8")

    review = grounding_review(root)
    assets_idx = sync_assets_index(root)
    brain_hash = compute_brain_hash(root)

    return {
        "ok": True,
        "used_external": used_external,
        "legacy_files_found": len(legacy),
        "assets_copied": copied_assets,
        "assets_total": assets_idx["image_count"],
        "asset_products": assets_idx["product_count"],
        "merged_notes": merged_notes,
        "meta_sync": {
            "ok": meta_sync.get("ok", False),
            "source": meta_sync.get("source"),
            "winners": len(meta_sync.get("winners") or []),
            "losers": len(meta_sync.get("losers") or []),
        },
        "grounding_review": review,
        "brain_hash": brain_hash,
    }
