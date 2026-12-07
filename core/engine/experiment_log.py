"""Recursive Experimentation Hub & Self-Reflection Loop Engine (Phase 8 / T8.6).

Manages single-variable incremental experiments (`v1 -> v2 -> v3`) across every
Ecommerce OS desk, grounded in real brand baselines (`brand_grounding`), Playbook
RAG cards (`core.knowledge.desk_rag`), and historical card outcomes
(`core.knowledge.card_outcomes`).

Canonical persistence inside a single brand scope (`<root>`):
  - `<root>/outputs/desk/recursive_experiments.json`
  - `<root>/outputs/desk/recursive_experiments_events.jsonl` (append-only log)

Side-effects on decision transitions (`won` / `lost`):
  1. Updates cited Playbook Card track records in `<root>/outputs/record-keeper/card_outcomes.json`
  2. Logs a concise, brand-wall-safe dated row to `<root>/brand_brain/recent-changes.md`
  3. Generates 2-3 follow-up single-variable child mutation candidates when `won`

Zero Unicode em dashes (`\\u2014`) in any persisted or returned text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

from core.engine import brand_brain, brand_grounding
from core.knowledge import card_outcomes

EM_DASH = "\u2014"
CARD_ID_RE = re.compile(r"\b(?:MB|CR|LP|GA|SA|OS|EM)-[A-Z]{2,4}-\d{4}\b")
_LOCK = threading.Lock()

DESKS: tuple[str, ...] = (
    "meta",
    "google",
    "creative_static",
    "creative_video",
    "creative_copy",
    "creative_influencer",
    "landing_cro",
    "seo_aeo",
    "offers",
    "audiences",
    "retention",
)

MUTATION_AXES: tuple[str, ...] = (
    "headline",
    "hook",
    "body_copy",
    "script_beat",
    "creative_format",
    "visual_lever",
    "avatar_segment",
    "offer_framing",
    "cta_button",
    "section_layout",
    "keyword_bid",
    "aeo_schema",
    "subject_line",
    "send_timing",
)

STATUSES: tuple[str, ...] = (
    "draft",
    "running",
    "won",
    "lost",
    "inconclusive",
    "paused",
)

DESK_LABELS: dict[str, str] = {
    "meta": "Meta Ads",
    "google": "Google Ads",
    "creative_static": "Creative Static",
    "creative_video": "Creative Video",
    "creative_copy": "Creative Copy",
    "creative_influencer": "Influencer & Creator",
    "landing_cro": "Landing & CRO",
    "seo_aeo": "SEO & AEO",
    "offers": "Offers & Pricing",
    "audiences": "Audiences",
    "retention": "Email & SMS",
}

AXIS_LABELS: dict[str, str] = {
    "headline": "Headline",
    "hook": "Opening Hook",
    "body_copy": "Body Copy",
    "script_beat": "Script Beat",
    "creative_format": "Creative Format",
    "visual_lever": "Visual Lever",
    "avatar_segment": "Avatar Segment",
    "offer_framing": "Offer Framing",
    "cta_button": "CTA Button",
    "section_layout": "Section Layout",
    "keyword_bid": "Keyword / Bid",
    "aeo_schema": "AEO Schema",
    "subject_line": "Subject Line",
    "send_timing": "Send Timing",
}

DESK_NAV_HASH: dict[str, str] = {
    "meta": "#today",
    "google": "#google-overview",
    "creative_static": "#creative-static",
    "creative_video": "#creative-video",
    "creative_copy": "#creative-static",
    "creative_influencer": "#creative-influencers",
    "landing_cro": "#lp-cro",
    "seo_aeo": "#seo-geo",
    "offers": "#lp-cro",
    "audiences": "#today",
    "retention": "#ret-flows",
}

DESK_RAG_MAP: dict[str, str] = {
    "meta": "meta",
    "google": "google_ads",
    "creative_static": "creative",
    "creative_video": "creative",
    "creative_copy": "creative",
    "creative_influencer": "creative",
    "landing_cro": "landing_cro",
    "seo_aeo": "seo_aeo",
    "offers": "landing_cro",
    "audiences": "meta",
    "retention": "retention",
}

DESK_DEFAULT_AXES: dict[str, tuple[str, ...]] = {
    "meta": ("hook", "creative_format", "avatar_segment", "offer_framing", "cta_button"),
    "google": ("keyword_bid", "headline", "body_copy", "offer_framing", "cta_button"),
    "creative_static": ("headline", "visual_lever", "offer_framing", "cta_button", "body_copy"),
    "creative_video": ("hook", "script_beat", "visual_lever", "creative_format", "cta_button"),
    "creative_copy": ("hook", "headline", "body_copy", "offer_framing", "cta_button"),
    "creative_influencer": ("hook", "script_beat", "avatar_segment", "offer_framing", "cta_button"),
    "landing_cro": ("section_layout", "headline", "offer_framing", "cta_button", "body_copy"),
    "seo_aeo": ("aeo_schema", "headline", "body_copy", "section_layout"),
    "offers": ("offer_framing", "headline", "cta_button", "section_layout"),
    "audiences": ("avatar_segment", "hook", "offer_framing", "creative_format"),
    "retention": ("subject_line", "send_timing", "offer_framing", "body_copy", "cta_button"),
}


# ------------------------------------------------------------------ Text & Atomic Persistence Helpers

def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean_text(val: Any) -> str:
    s = brand_brain.strip_em_dashes(str(val if val is not None else ""))
    s = re.sub(r"[ \t]{2,}", " ", s)
    return s.strip()


def _clean_obj(obj: Any) -> Any:
    """Recursively strip all Unicode \\u2014 em dashes from returned structures."""
    if isinstance(obj, str):
        return brand_brain.strip_em_dashes(obj)
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _safe_root(root: str | Path) -> Path:
    return Path(root).resolve()


def _resolve_under_root(root: Path, rel: str) -> Path:
    r = _safe_root(root)
    target = (r / rel).resolve()
    try:
        target.relative_to(r)
    except ValueError as exc:
        raise ValueError(f"Path escapes brand workspace: {rel}") from exc
    return target


def _store_path(root: Path) -> Path:
    return _resolve_under_root(root, "outputs/desk/recursive_experiments.json")


def _events_path(root: Path) -> Path:
    return _resolve_under_root(root, "outputs/desk/recursive_experiments_events.jsonl")


def _read_json(path: Path, default: Any) -> Any:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            pass
    return default


def _write_json_atomic(path: Path, data: Any) -> None:
    """Atomically write JSON with fsync and zero em dashes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = _clean_obj(data)
    text = json.dumps(cleaned, ensure_ascii=False, indent=2, default=str)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _append_event(root: Path, event: dict) -> None:
    p = _events_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(_clean_obj(event), ensure_ascii=False, default=str)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
        fh.flush()


def _dedupe_strs(items: list[Any], *, limit: int | None = None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items or []:
        s = _clean_text(raw)
        if not s:
            continue
        if s not in seen:
            seen.add(s)
            out.append(s)
            if limit is not None and len(out) >= limit:
                break
    return out


def _extract_card_ids(raw_cards: Any, *texts: str) -> list[str]:
    cards: list[str] = []
    if isinstance(raw_cards, str):
        parts = [p.strip() for p in re.split(r"[\s,;]+", raw_cards) if p.strip()]
        cards.extend(parts)
    elif isinstance(raw_cards, (list, tuple, set)):
        cards.extend(str(c).strip() for c in raw_cards if str(c).strip())
    for txt in texts:
        if txt:
            cards.extend(CARD_ID_RE.findall(str(txt)))
    return _dedupe_strs(cards)


def _normalize_desk(raw: Any, *, default: str = "meta", allow_empty_default: bool = True) -> str:
    val = str(raw or "").strip().lower()
    if not val:
        if allow_empty_default:
            return default
        raise ValueError(f"Invalid desk '{raw}'. Must be one of: {', '.join(DESKS)}")
    if val not in DESKS:
        raise ValueError(f"Invalid desk '{val}'. Must be one of: {', '.join(DESKS)}")
    return val


def _normalize_axis(raw: Any, *, default: str = "headline", allow_empty_default: bool = True) -> str:
    val = str(raw or "").strip().lower()
    if not val:
        if allow_empty_default:
            return default
        raise ValueError(f"Invalid mutation_axis '{raw}'. Must be one of: {', '.join(MUTATION_AXES)}")
    if val not in MUTATION_AXES:
        raise ValueError(f"Invalid mutation_axis '{val}'. Must be one of: {', '.join(MUTATION_AXES)}")
    return val


def _normalize_status(raw: Any, *, default: str = "draft") -> str:
    val = str(raw or "").strip().lower()
    if not val:
        return default
    if val not in STATUSES:
        raise ValueError(f"Invalid status '{val}'. Must be one of: {', '.join(STATUSES)}")
    return val


def _normalize_record(raw: dict) -> dict:
    """Normalize a stored experiment entry defensively so legacy records also load cleanly."""
    eid = _clean_text(raw.get("id") or f"exp_{secrets.token_hex(4)}")
    desk = str(raw.get("desk") or "meta").strip().lower()
    if desk not in DESKS:
        desk = "meta"
    axis = str(raw.get("mutation_axis") or "hook").strip().lower()
    if axis not in MUTATION_AXES:
        axis = "hook"
    status = str(raw.get("status") or "draft").strip().lower()
    if status not in STATUSES:
        status = "draft"
    version = max(1, int(raw.get("version") or 1))
    parent_id = _clean_text(raw.get("parent_experiment_id") or "") or None
    root_id = _clean_text(raw.get("lineage_root_id") or "") or eid
    title = _clean_text(raw.get("title") or raw.get("name") or "Experiment")
    hypothesis = _clean_text(raw.get("hypothesis") or raw.get("angle") or "")
    learnings = _clean_text(raw.get("learnings") or raw.get("takeaway") or raw.get("note") or "")
    cards = _extract_card_ids(raw.get("grounded_cards") or raw.get("card_ids") or [], title, hypothesis, learnings)
    sources = _dedupe_strs(list(raw.get("grounded_sources") or []))

    return _clean_obj({
        "id": eid,
        "title": title,
        "hypothesis": hypothesis,
        "desk": desk,
        "desk_label": DESK_LABELS.get(desk, desk),
        "mutation_axis": axis,
        "mutation_axis_label": AXIS_LABELS.get(axis, axis),
        "status": status,
        "version": version,
        "parent_experiment_id": parent_id,
        "lineage_root_id": root_id,
        "baseline_ref": _clean_text(raw.get("baseline_ref") or ""),
        "control_summary": _clean_text(raw.get("control_summary") or raw.get("control") or ""),
        "variant_summary": _clean_text(raw.get("variant_summary") or raw.get("variant") or ""),
        "metric_name": _clean_text(raw.get("metric_name") or raw.get("metric") or "ROAS"),
        "target_lift_pct": raw.get("target_lift_pct"),
        "probability_score": max(15, min(95, int(raw.get("probability_score") or 50))),
        "probability_reason": _clean_text(raw.get("probability_reason") or ""),
        "grounded_cards": cards,
        "grounded_sources": sources,
        "navigate_hash": _clean_text(raw.get("navigate_hash") or DESK_NAV_HASH.get(desk, "#today")),
        "observed_value": _clean_obj(raw.get("observed_value")),
        "sample_size": raw.get("sample_size"),
        "lift_pct": raw.get("lift_pct"),
        "learnings": learnings,
        "decided_at": _clean_text(raw.get("decided_at") or "") or None,
        "decided_by": _clean_text(raw.get("decided_by") or "") or None,
        "decision_logged": bool(raw.get("decision_logged", status in ("won", "lost") and bool(raw.get("decided_at")))),
        "card_outcomes_recorded": bool(raw.get("card_outcomes_recorded", False)),
        "recent_change_logged": bool(raw.get("recent_change_logged", False)),
        "created_by": _clean_text(raw.get("created_by") or "owner"),
        "created_at": _clean_text(raw.get("created_at") or _now_iso()),
        "updated_at": _clean_text(raw.get("updated_at") or raw.get("created_at") or _now_iso()),
    })


def _load_experiments(root: Path) -> list[dict]:
    p = _store_path(root)
    data = _read_json(p, {"experiments": []})
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = data.get("experiments") or data.get("items") or []
    else:
        rows = []
    return [_normalize_record(r) for r in rows if isinstance(r, dict)]


def _save_experiments(root: Path, items: list[dict]) -> None:
    p = _store_path(root)
    _write_json_atomic(p, {
        "experiments": items,
        "updated_at": _now_iso(),
    })


def _strip_version_suffix(title: str) -> str:
    return re.sub(r"\s*\(v\d+(?:\s*:\s*[^)]*)?\)\s*$", "", str(title or ""), flags=re.I).strip()


# ------------------------------------------------------------------ Proven Baselines Discovery

def _infer_cro_axis(section: str) -> str:
    s = str(section or "").lower()
    if any(k in s for k in ("cta", "button", "cart")):
        return "cta_button"
    if any(k in s for k in ("offer", "guarantee", "price", "bundle")):
        return "offer_framing"
    if any(k in s for k in ("headline", "title", "h1")):
        return "headline"
    return "section_layout"


def _safe_grounding_packet(root: Path) -> dict:
    try:
        return brand_grounding.build_grounding_packet(root)
    except Exception:
        return {}


def _discover_proven_winners(root: Path) -> list[dict]:
    """Pull real read-only winning baselines from Brand Grounding, CRO Tracker, Meta Ledger, and Experiment Log.

    Never fabricates numeric metrics; attaches real performance metrics only where genuinely present.
    """
    root = Path(root)
    pkt = _safe_grounding_packet(root)
    exps = _load_experiments(root)

    winners: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()

    def _add(item: dict) -> None:
        title = _clean_text(item.get("title") or "")
        src = _clean_text(item.get("source") or "ads_manager")
        if not title:
            return
        key = (src, re.sub(r"\s+", " ", title.lower()).strip())
        if key in seen_keys:
            return
        seen_keys.add(key)
        winners.append(_clean_obj(item))

    # 1. Experiment Log winners (`outputs/desk/recursive_experiments.json` marked `won`)
    for rec in exps:
        if rec.get("status") != "won":
            continue
        ev_bits = []
        if rec.get("observed_value") not in (None, ""):
            ev_bits.append(f"{rec['metric_name']}: {rec['observed_value']}")
        if rec.get("lift_pct") is not None:
            ev_bits.append(f"{float(rec['lift_pct']):+.1f}% lift")
        if rec.get("sample_size"):
            ev_bits.append(f"n={rec['sample_size']}")
        if rec.get("learnings"):
            ev_bits.append(rec["learnings"])
        _add({
            "id": f"win_{rec['id']}",
            "experiment_id": rec["id"],
            "source": "experiment_log",
            "source_label": "Experiment Log",
            "desk": rec["desk"],
            "desk_label": rec["desk_label"],
            "mutation_axis": rec["mutation_axis"],
            "mutation_axis_label": rec["mutation_axis_label"],
            "title": rec["title"],
            "baseline_ref": rec.get("baseline_ref") or rec["title"],
            "evidence": " | ".join(ev_bits) if ev_bits else "Marked won in Experiment Log",
            "metric_label": rec.get("metric_name") or "",
            "observed_value": rec.get("observed_value"),
            "lift_pct": rec.get("lift_pct"),
            "sample_size": rec.get("sample_size"),
            "version": rec.get("version", 1),
            "grounded_cards": rec.get("grounded_cards") or [],
            "navigate_hash": DESK_NAV_HASH.get(rec["desk"], "#today"),
        })

    # Also include any experiment_winners surfaced by a mocked or legacy grounding packet if not already added
    for pw in pkt.get("experiment_winners") or []:
        if not isinstance(pw, dict):
            continue
        pid = _clean_text(pw.get("id") or "")
        ptitle = _clean_text(pw.get("title") or "")
        if not ptitle:
            continue
        if any(w.get("experiment_id") == pid or w.get("title", "").lower() == ptitle.lower() for w in winners):
            continue
        _add({
            "id": f"win_pkt_{pid or hashlib.sha1(ptitle.encode()).hexdigest()[:8]}",
            "experiment_id": pid or None,
            "source": "experiment_log",
            "source_label": "Experiment Log",
            "desk": "meta",
            "desk_label": DESK_LABELS["meta"],
            "mutation_axis": "hook",
            "mutation_axis_label": AXIS_LABELS["hook"],
            "title": ptitle,
            "baseline_ref": ptitle,
            "evidence": _clean_text(pw.get("takeaway") or pw.get("angle") or "Won experiment in grounding packet"),
            "metric_label": _clean_text(pw.get("metric") or ""),
            "observed_value": None,
            "lift_pct": pw.get("lift"),
            "sample_size": None,
            "version": 1,
            "grounded_cards": [],
            "navigate_hash": "#today",
        })

    # 2. CRO Tracker winners (`outputs/landing_desk/cro.json`, read-only)
    cro_data = _read_json(_resolve_under_root(root, "outputs/landing_desk/cro.json"), {})
    for ce in (cro_data.get("experiments") or []) if isinstance(cro_data, dict) else []:
        if not isinstance(ce, dict) or str(ce.get("status") or "").lower() != "won":
            continue
        axis = _infer_cro_axis(ce.get("target_section") or "")
        lift = ce.get("lift_pct")
        pmetric = _clean_text(ce.get("primary_metric") or "Conversion Rate")
        ev_bits = []
        if lift is not None:
            ev_bits.append(f"{float(lift):+.1f}% {pmetric}")
        if ce.get("notes"):
            ev_bits.append(_clean_text(ce["notes"]))
        elif ce.get("hypothesis"):
            ev_bits.append(_clean_text(ce["hypothesis"]))
        _add({
            "id": f"cro_{ce.get('id') or hashlib.sha1(str(ce.get('title')).encode()).hexdigest()[:8]}",
            "experiment_id": None,
            "source": "cro_tracker",
            "source_label": "CRO Tracker",
            "desk": "landing_cro",
            "desk_label": DESK_LABELS["landing_cro"],
            "mutation_axis": axis,
            "mutation_axis_label": AXIS_LABELS[axis],
            "title": _clean_text(ce.get("title") or ce.get("hypothesis") or "CRO Winner"),
            "baseline_ref": _clean_text(ce.get("variant_desc") or ce.get("title") or ce.get("hypothesis")),
            "evidence": " | ".join(ev_bits) if ev_bits else "Verified CRO A/B winner",
            "metric_label": pmetric,
            "observed_value": None,
            "lift_pct": lift,
            "sample_size": None,
            "version": 1,
            "grounded_cards": [],
            "navigate_hash": "#lp-cro",
        })

    # 3. Meta Buyer Ledger / Experiments winners (`outputs/desk/experiments.json`, read-only)
    meta_exp_data = _read_json(_resolve_under_root(root, "outputs/desk/experiments.json"), {})
    for me in (meta_exp_data.get("experiments") or []) if isinstance(meta_exp_data, dict) else []:
        if not isinstance(me, dict):
            continue
        res = me.get("result") if isinstance(me.get("result"), dict) else {}
        verdict = str(res.get("verdict") or "").strip().lower()
        if str(me.get("status") or "").lower() != "finished" or verdict != "worked":
            continue
        kind = str(me.get("kind") or "").lower()
        desk = "audiences" if kind in ("audience", "age_gender") else "meta"
        axis = "avatar_segment" if desk == "audiences" else ("cta_button" if kind == "cta" else "creative_format")
        ev = _clean_text(res.get("note") or me.get("why") or me.get("hypothesis") or "Worked in Meta experiments ledger")
        _add({
            "id": f"meta_{me.get('id') or hashlib.sha1(str(me.get('title')).encode()).hexdigest()[:8]}",
            "experiment_id": None,
            "source": "meta_ledger",
            "source_label": "Meta Ledger",
            "desk": desk,
            "desk_label": DESK_LABELS[desk],
            "mutation_axis": axis,
            "mutation_axis_label": AXIS_LABELS[axis],
            "title": _clean_text(me.get("title") or "Meta Experiment Winner"),
            "baseline_ref": _clean_text(me.get("title") or me.get("value") or "Meta Winner"),
            "evidence": ev,
            "metric_label": _clean_text(me.get("metric_label") or me.get("metric") or ""),
            "observed_value": None,
            "lift_pct": None,
            "sample_size": None,
            "version": 1,
            "grounded_cards": [],
            "navigate_hash": "#today",
        })

    # 4. Ads Manager / Historical Ad Copy & Reference Scripts from Brand Grounding
    repo_data = _read_json(_resolve_under_root(root, "playbooks/ad_copy_repo.json"), {})
    repo_by_hl: dict[str, dict] = {}
    for ad in (repo_data.get("items") or []) if isinstance(repo_data, dict) else []:
        if not isinstance(ad, dict):
            continue
        hl = _clean_text(ad.get("headline") or "").lower()
        if hl and hl not in repo_by_hl:
            repo_by_hl[hl] = ad

    # Also inspect real winning-ads.md structured ads (read-only)
    try:
        wa_ads = (brand_brain.parse_winning_ads(root) or {}).get("ads") or []
    except Exception:
        wa_ads = []

    for wa in wa_ads[:6]:
        hook = _clean_text(wa.get("hook") or wa.get("title") or "")
        if not hook:
            continue
        fmt = str(wa.get("format") or "").lower()
        desk = "creative_video" if "video" in fmt or "ugc" in fmt or "reel" in fmt else "creative_static"
        perf = _clean_text(wa.get("performance") or wa.get("why_worked") or "Logged in Brand Brain winning-ads.md")
        _add({
            "id": f"wa_{hashlib.sha1(hook.encode()).hexdigest()[:8]}",
            "experiment_id": None,
            "source": "ads_manager",
            "source_label": "Ads Manager",
            "desk": desk,
            "desk_label": DESK_LABELS[desk],
            "mutation_axis": "hook" if desk == "creative_video" else "headline",
            "mutation_axis_label": AXIS_LABELS["hook" if desk == "creative_video" else "headline"],
            "title": hook,
            "baseline_ref": hook,
            "evidence": perf,
            "metric_label": "",
            "observed_value": None,
            "lift_pct": None,
            "sample_size": None,
            "version": 1,
            "grounded_cards": [],
            "navigate_hash": DESK_NAV_HASH[desk],
        })

    # Reference scripts from Brand Grounding packet
    for sc in (pkt.get("reference_scripts") or [])[:6]:
        if not isinstance(sc, dict):
            continue
        kind = str(sc.get("kind") or "video_script").lower()
        desk = "creative_influencer" if kind == "influencer_script" else ("creative_static" if kind == "ad_copy" else "creative_video")
        title = _clean_text(sc.get("title") or sc.get("hook") or "")
        hook = _clean_text(sc.get("hook") or title)
        note = _clean_text(sc.get("performance_note") or "")
        _add({
            "id": f"ref_{sc.get('id') or hashlib.sha1(title.encode()).hexdigest()[:8]}",
            "experiment_id": None,
            "source": "ads_manager",
            "source_label": "Ads Manager",
            "desk": desk,
            "desk_label": DESK_LABELS[desk],
            "mutation_axis": "hook",
            "mutation_axis_label": AXIS_LABELS["hook"],
            "title": title,
            "baseline_ref": hook or title,
            "evidence": note if note else f"Reference {kind.replace('_', ' ')} baseline",
            "metric_label": "",
            "observed_value": None,
            "lift_pct": None,
            "sample_size": None,
            "version": 1,
            "grounded_cards": [],
            "navigate_hash": DESK_NAV_HASH[desk],
        })

    # Historical winning headlines from Brand Grounding packet
    for hl in (pkt.get("winning_headlines") or [])[:8]:
        hl_s = _clean_text(hl)
        if not hl_s:
            continue
        matched = repo_by_hl.get(hl_s.lower())
        desk = "creative_static"
        ev_txt = "Historical headline in Brand Grounding"
        obs_val = None
        metric_lbl = ""
        samp = None
        if matched:
            fmt = str(matched.get("format") or "").lower()
            if "video" in fmt:
                desk = "creative_video"
            roas = matched.get("roas")
            spend = matched.get("spend")
            purch = matched.get("purchases")
            bits = []
            if roas not in (None, "", 0, 0.0):
                bits.append(f"{float(roas):.2f}x ROAS")
                obs_val = f"{float(roas):.2f}x ROAS"
                metric_lbl = "ROAS"
            if purch not in (None, "", 0):
                bits.append(f"{int(purch)} purchases")
                samp = int(purch)
            if spend not in (None, "", 0, 0.0):
                bits.append(f"spend {float(spend):.0f}")
            if bits:
                ev_txt = " | ".join(bits)
        _add({
            "id": f"hl_{hashlib.sha1(hl_s.encode()).hexdigest()[:8]}",
            "experiment_id": None,
            "source": "ads_manager",
            "source_label": "Ads Manager",
            "desk": desk,
            "desk_label": DESK_LABELS[desk],
            "mutation_axis": "headline",
            "mutation_axis_label": AXIS_LABELS["headline"],
            "title": hl_s,
            "baseline_ref": hl_s,
            "evidence": ev_txt,
            "metric_label": metric_lbl,
            "observed_value": obs_val,
            "lift_pct": None,
            "sample_size": samp,
            "version": 1,
            "grounded_cards": [],
            "navigate_hash": DESK_NAV_HASH[desk],
        })

    # Historical winning hooks if not already covered
    for hk in (pkt.get("winning_hooks") or [])[:4]:
        hk_s = _clean_text(hk)
        if not hk_s:
            continue
        _add({
            "id": f"hk_{hashlib.sha1(hk_s.encode()).hexdigest()[:8]}",
            "experiment_id": None,
            "source": "ads_manager",
            "source_label": "Ads Manager",
            "desk": "creative_video",
            "desk_label": DESK_LABELS["creative_video"],
            "mutation_axis": "hook",
            "mutation_axis_label": AXIS_LABELS["hook"],
            "title": hk_s,
            "baseline_ref": hk_s,
            "evidence": "Historical hook in Brand Grounding",
            "metric_label": "",
            "observed_value": None,
            "lift_pct": None,
            "sample_size": None,
            "version": 1,
            "grounded_cards": [],
            "navigate_hash": DESK_NAV_HASH["creative_video"],
        })

    return _clean_obj(winners)


# ------------------------------------------------------------------ Deterministic Probability Scoring

def compute_probability_score(
    root: Path,
    *,
    desk: str,
    mutation_axis: str,
    parent_experiment_id: str | None = None,
    grounded_cards: list[str] | None = None,
    experiments: list[dict] | None = None,
) -> tuple[int, str]:
    """Deterministic 0-100 probability score (clamped [15, 95]) + transparent breakdown."""
    root = Path(root)
    desk_k = _normalize_desk(desk, default="meta", allow_empty_default=True)
    axis_k = _normalize_axis(mutation_axis, default="hook", allow_empty_default=True)
    exps = [_normalize_record(e) if isinstance(e, dict) else e for e in experiments] if experiments is not None else _load_experiments(root)

    decided_axis = [e for e in exps if e.get("mutation_axis") == axis_k and e.get("status") in ("won", "lost")]
    decided_desk = [e for e in exps if e.get("desk") == desk_k and e.get("status") in ("won", "lost")]

    axis_won = sum(1 for e in decided_axis if e.get("status") == "won")
    axis_n = len(decided_axis)
    desk_won = sum(1 for e in decided_desk if e.get("status") == "won")
    desk_n = len(decided_desk)

    axis_delta = int(round((axis_won / axis_n - 0.5) * 24 * min(1.0, axis_n / 3.0))) if axis_n > 0 else 0
    desk_delta = int(round((desk_won / desk_n - 0.5) * 16 * min(1.0, desk_n / 3.0))) if desk_n > 0 else 0

    parent_id_clean = _clean_text(parent_experiment_id or "") or None
    parent_exp = next((e for e in exps if parent_id_clean and e.get("id") == parent_id_clean), None)
    parent_is_won = bool(parent_exp and parent_exp.get("status") == "won")
    parent_delta = 15 if parent_is_won else 0

    card_ids = _extract_card_ids(grounded_cards or [])
    try:
        outcomes = card_outcomes.load_outcomes(root)
    except Exception:
        outcomes = {}

    total_right = sum(int((outcomes.get(cid) or {}).get("right") or 0) for cid in card_ids)
    total_wrong = sum(int((outcomes.get(cid) or {}).get("wrong") or 0) for cid in card_ids)
    rag_delta = 3 if card_ids else 0
    if total_right + total_wrong > 0:
        laplace_rate = (total_right + 1.0) / (total_right + total_wrong + 2.0)
        card_outcome_delta = int(round((laplace_rate - 0.5) * 28))
    else:
        card_outcome_delta = 0

    base = 44
    raw = base + axis_delta + desk_delta + parent_delta + rag_delta + card_outcome_delta
    score = max(15, min(95, int(round(raw))))

    parts = [
        f"Base {base}",
        f"Axis {axis_k}: {axis_delta:+d} ({axis_won}/{axis_n} won)",
        f"Desk {desk_k}: {desk_delta:+d} ({desk_won}/{desk_n} won)",
        f"Parent winner boost: +15 ({parent_id_clean})" if parent_is_won else "Parent baseline: +0 (cold start)",
        f"RAG cards: +{rag_delta} ({len(card_ids)} cited), outcomes {card_outcome_delta:+d} ({total_right} right, {total_wrong} wrong)",
    ]
    if raw != score:
        parts.append(f"clamped from {raw} to {score}")
    reason = _clean_text(" | ".join(parts) + f" -> {score}/100")
    return score, reason


# ------------------------------------------------------------------ Next Single-Variable Mutation Engine

def _lazy_rag_cards(root: Path, desk: str, query: str, limit: int = 3) -> tuple[list[str], list[dict]]:
    """Safely query core.knowledge.desk_rag with graceful fallback if unavailable."""
    rag_desk = DESK_RAG_MAP.get(desk, "experiment")
    try:
        from core.knowledge import desk_rag
    except Exception:
        return [], []
    if desk_rag is None or not hasattr(desk_rag, "retrieve_for_desk"):
        return [], []
    try:
        res = desk_rag.retrieve_for_desk(root, rag_desk, _clean_text(query), limit=limit)
    except Exception:
        return [], []
    cards = res.get("cards") if isinstance(res, dict) else []
    if not isinstance(cards, list):
        return [], []
    ids: list[str] = []
    details: list[dict] = []
    for c in cards[:limit]:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        cid = _clean_text(c["id"])
        ids.append(cid)
        details.append(_clean_obj({
            "id": cid,
            "title": c.get("title") or cid,
            "claim": c.get("claim") or "",
            "topic": c.get("topic") or "",
            "authority_tier": c.get("authority_tier"),
            "track_record": c.get("track_record") or {},
        }))
    return ids, details


def _build_single_var_candidate(
    root: Path,
    *,
    desk: str,
    mutation_axis: str,
    baseline_ref: str,
    baseline_source: str,
    parent_experiment_id: str | None,
    pkt: dict,
    exps: list[dict],
    extra_cards: list[str] | None = None,
) -> dict:
    desk_lbl = DESK_LABELS.get(desk, desk)
    axis_lbl = AXIS_LABELS.get(mutation_axis, mutation_axis)
    hero = _clean_text(((pkt.get("products") or {}).get("hero_product")) or pkt.get("brand_name") or "hero offer")
    quotes = pkt.get("customer_quotes") or []
    top_pain = _clean_text(next((q.get("text") for q in quotes if isinstance(q, dict) and q.get("text")), ""))
    offers = ((pkt.get("storefront") or {}).get("offers")) or []
    top_offer = _clean_text(offers[0] if offers else "")

    rag_query = f"{axis_lbl} {desk_lbl} {baseline_ref} {hero}".strip()
    rag_ids, rag_details = _lazy_rag_cards(root, desk, rag_query, limit=3)
    grounded_cards = _dedupe_strs([*(extra_cards or []), *rag_ids], limit=5)

    grounded_sources = _dedupe_strs([
        baseline_source,
        "playbook_rag" if rag_ids else "",
        "brand_grounding" if pkt else "",
    ])

    score, reason = compute_probability_score(
        root,
        desk=desk,
        mutation_axis=mutation_axis,
        parent_experiment_id=parent_experiment_id,
        grounded_cards=grounded_cards,
        experiments=exps,
    )

    short_base = baseline_ref[:72] + ("..." if len(baseline_ref) > 72 else "")
    title = _clean_text(f"{desk_lbl}: Test {axis_lbl} on '{short_base}'")
    context_cue = ""
    if mutation_axis in ("hook", "avatar_segment") and top_pain:
        context_cue = f" Anchor copy on verified buyer phrasing: '{top_pain[:90]}'."
    elif mutation_axis == "offer_framing" and top_offer:
        context_cue = f" Frame storefront value around '{top_offer[:80]}'."
    elif hero:
        context_cue = f" Keep {hero} product proof fixed."

    if parent_experiment_id:
        hypothesis = _clean_text(
            f"Keep winning baseline '{short_base}' constant and isolate 1 variable ({axis_lbl}) "
            f"on {desk_lbl} to beat the current winner.{context_cue}"
        )
    else:
        hypothesis = _clean_text(
            f"Isolate 1 variable ({axis_lbl}) against baseline '{short_base}' on {desk_lbl} "
            f"to establish a measurable lift before scaling.{context_cue}"
        )

    sid = "sug_" + hashlib.sha1(f"{desk}|{mutation_axis}|{baseline_ref}|{parent_experiment_id or ''}".encode()).hexdigest()[:10]
    return _clean_obj({
        "suggestion_id": sid,
        "title": title,
        "hypothesis": hypothesis,
        "desk": desk,
        "desk_label": desk_lbl,
        "mutation_axis": mutation_axis,
        "mutation_axis_label": axis_lbl,
        "baseline_ref": baseline_ref,
        "baseline_source": baseline_source,
        "single_variable_change": _clean_text(f"Keep '{short_base}' constant -> mutate {axis_lbl}"),
        "parent_experiment_id": parent_experiment_id,
        "probability_score": score,
        "probability_reason": reason,
        "grounded_cards": grounded_cards,
        "grounded_card_details": rag_details,
        "grounded_sources": grounded_sources,
        "navigate_hash": DESK_NAV_HASH.get(desk, "#today"),
    })


def suggest_next_mutations(root: Path, *, limit: int = 8) -> list[dict]:
    """Generate ranked, single-variable next tests grounded in proven winners and Playbook RAG cards."""
    root = Path(root)
    exps = _load_experiments(root)
    winners = _discover_proven_winners(root)
    pkt = _safe_grounding_packet(root)

    active_signatures = {
        (e.get("desk"), e.get("mutation_axis"), (e.get("baseline_ref") or "").lower())
        for e in exps
        if e.get("status") in ("draft", "running")
    }
    tested_children_axes: dict[str, set[str]] = {}
    for e in exps:
        pid = e.get("parent_experiment_id")
        if pid:
            tested_children_axes.setdefault(pid, set()).add(str(e.get("mutation_axis") or ""))

    candidates: list[dict] = []
    seen_cand_keys: set[tuple[str, str, str]] = set()

    def _add_candidate(**kwargs: Any) -> None:
        key = (
            kwargs["desk"],
            kwargs["mutation_axis"],
            kwargs["baseline_ref"].lower(),
        )
        if key in seen_cand_keys or key in active_signatures:
            return
        seen_cand_keys.add(key)
        candidates.append(_build_single_var_candidate(root, pkt=pkt, exps=exps, **kwargs))

    # 1. Incremental +1 variable mutations from real proven winners
    for w in winners[:10]:
        desk = w.get("desk") if w.get("desk") in DESKS else "meta"
        current_axis = w.get("mutation_axis") if w.get("mutation_axis") in MUTATION_AXES else ""
        pid = w.get("experiment_id")
        already_tried = tested_children_axes.get(pid, set()) if pid else set()
        axes_pool = [
            ax for ax in DESK_DEFAULT_AXES.get(desk, MUTATION_AXES)
            if ax != current_axis and ax not in already_tried
        ]
        if not axes_pool:
            axes_pool = [ax for ax in MUTATION_AXES if ax != current_axis]
        for ax in axes_pool[:2]:
            _add_candidate(
                desk=desk,
                mutation_axis=ax,
                baseline_ref=w.get("baseline_ref") or w.get("title") or "Proven baseline",
                baseline_source=w.get("source") or "ads_manager",
                parent_experiment_id=pid,
                extra_cards=w.get("grounded_cards") or [],
            )

    # 2. Ensure balanced multi-desk brand-grounded coverage (especially if brand has few/no winners yet)
    hero = _clean_text(((pkt.get("products") or {}).get("hero_product")) or pkt.get("brand_name") or "Core Catalog")
    store_url = _clean_text(pkt.get("store_url") or ((pkt.get("storefront") or {}).get("url")) or "Storefront PDP")
    default_slots: list[tuple[str, str, str]] = [
        ("creative_static", "headline", f"Hero static baseline: {hero}"),
        ("creative_video", "hook", f"Hero video baseline: {hero}"),
        ("landing_cro", "section_layout", f"Landing page baseline: {store_url}"),
        ("google", "keyword_bid", f"Search & Shopping baseline: {hero}"),
        ("seo_aeo", "aeo_schema", f"Answer-engine baseline: {hero}"),
        ("meta", "creative_format", f"Meta prospecting baseline: {hero}"),
    ]
    for dsk, ax, bref in default_slots:
        if len(candidates) >= max(limit, 8) + 4:
            break
        _add_candidate(
            desk=dsk,
            mutation_axis=ax,
            baseline_ref=bref,
            baseline_source="brand_grounding",
            parent_experiment_id=None,
            extra_cards=None,
        )

    candidates.sort(
        key=lambda c: (
            -int(c.get("probability_score") or 0),
            -(1 if c.get("parent_experiment_id") else 0),
            -len(c.get("grounded_cards") or []),
            str(c.get("desk") or ""),
            str(c.get("title") or ""),
        )
    )
    cap = max(1, int(limit or 8))
    return _clean_obj(candidates[:cap])


# ------------------------------------------------------------------ CRUD, Verdict & Recursive Lineage

def create_experiment(root: Path, payload: dict, by: str = "owner") -> dict:
    """Create a new recursive experiment (v1 or child v+1) and persist atomically."""
    root = Path(root)
    data = dict(payload or {})

    title = _clean_text(data.get("title") or "")
    hypothesis = _clean_text(data.get("hypothesis") or "")
    if not title:
        raise ValueError("Experiment title is required")
    if not hypothesis:
        raise ValueError("Experiment hypothesis is required")

    parent_id = _clean_text(data.get("parent_experiment_id") or "") or None
    status = _normalize_status(data.get("status"), default="draft")
    raw_desk = data.get("desk")
    raw_axis = data.get("mutation_axis")

    with _LOCK:
        exps = _load_experiments(root)
        parent = None
        if parent_id:
            parent = next((e for e in exps if e["id"] == parent_id), None)
            if parent is None:
                raise ValueError(f"Parent experiment not found: {parent_id}")

        default_desk = parent["desk"] if parent else "meta"
        desk = _normalize_desk(raw_desk, default=default_desk, allow_empty_default=True)
        axis = _normalize_axis(raw_axis, default="hook", allow_empty_default=True)

        exp_id = _clean_text(data.get("id") or "") or (
            f"exp_{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(3)}"
        )
        if any(e["id"] == exp_id for e in exps):
            exp_id = f"{exp_id}_{secrets.token_hex(2)}"

        version = (int(parent.get("version") or 1) + 1) if parent else 1
        lineage_root_id = str(parent.get("lineage_root_id") or parent["id"]) if parent else exp_id

        baseline_ref = _clean_text(
            data.get("baseline_ref")
            if data.get("baseline_ref") not in (None, "")
            else ((parent.get("baseline_ref") or parent.get("title")) if parent else "")
        )
        grounded_cards = _extract_card_ids(
            data.get("grounded_cards") if "grounded_cards" in data else data.get("card_ids"),
            title,
            hypothesis,
        )
        raw_sources = data.get("grounded_sources")
        if isinstance(raw_sources, str):
            sources_in = [s.strip() for s in raw_sources.split(",") if s.strip()]
        elif isinstance(raw_sources, (list, tuple)):
            sources_in = list(raw_sources)
        else:
            sources_in = []
        if data.get("baseline_source"):
            sources_in.append(str(data["baseline_source"]))
        if grounded_cards and "playbook_rag" not in sources_in:
            sources_in.append("playbook_rag")
        if parent and parent.get("grounded_sources"):
            sources_in.extend(parent["grounded_sources"])
        grounded_sources = _dedupe_strs(sources_in)

        score, reason = compute_probability_score(
            root,
            desk=desk,
            mutation_axis=axis,
            parent_experiment_id=parent_id,
            grounded_cards=grounded_cards,
            experiments=exps,
        )

        now = _now_iso()
        lift_raw = data.get("lift_pct")
        lift_val = round(float(lift_raw), 2) if lift_raw not in (None, "") else None
        sample_raw = data.get("sample_size")
        sample_val = int(sample_raw) if sample_raw not in (None, "") else None
        target_lift_raw = data.get("target_lift_pct")
        target_lift_val = round(float(target_lift_raw), 2) if target_lift_raw not in (None, "") else None

        rec = _normalize_record({
            "id": exp_id,
            "title": title,
            "hypothesis": hypothesis,
            "desk": desk,
            "mutation_axis": axis,
            "status": status,
            "version": version,
            "parent_experiment_id": parent_id,
            "lineage_root_id": lineage_root_id,
            "baseline_ref": baseline_ref,
            "control_summary": data.get("control_summary") or data.get("control") or "",
            "variant_summary": data.get("variant_summary") or data.get("variant") or "",
            "metric_name": data.get("metric_name") or data.get("metric") or "ROAS",
            "target_lift_pct": target_lift_val,
            "probability_score": score,
            "probability_reason": reason,
            "grounded_cards": grounded_cards,
            "grounded_sources": grounded_sources,
            "navigate_hash": DESK_NAV_HASH.get(desk, "#today"),
            "observed_value": data.get("observed_value"),
            "sample_size": sample_val,
            "lift_pct": lift_val,
            "learnings": data.get("learnings") or data.get("notes") or "",
            "decided_at": now if status in ("won", "lost", "inconclusive") else None,
            "decided_by": by if status in ("won", "lost", "inconclusive") else None,
            "decision_logged": False,
            "card_outcomes_recorded": False,
            "recent_change_logged": False,
            "created_by": _clean_text(by or "owner"),
            "created_at": now,
            "updated_at": now,
        })

        exps.insert(0, rec)
        _save_experiments(root, exps)
        _append_event(root, {
            "at": now,
            "event_type": "created",
            "experiment_id": rec["id"],
            "lineage_root_id": rec["lineage_root_id"],
            "parent_experiment_id": rec["parent_experiment_id"],
            "version": rec["version"],
            "desk": rec["desk"],
            "mutation_axis": rec["mutation_axis"],
            "status": rec["status"],
            "probability_score": rec["probability_score"],
            "by": rec["created_by"],
        })

    return _clean_obj({"ok": True, "experiment": rec})


def _record_card_outcomes_compat(root: Path, card_ids: list[str], won: bool, exp_id: str, note: str) -> int:
    """Record won/lost card outcomes via card_outcomes.record_experiment_outcome or atomic compatible write."""
    if not card_ids:
        return 0
    if hasattr(card_outcomes, "record_experiment_outcome"):
        res = card_outcomes.record_experiment_outcome(
            root,
            card_ids,
            won=won,
            source_id=exp_id,
            note=_clean_text(note),
        )
        return int(res.get("recorded") or 0)

    out_rel = getattr(card_outcomes, "OUT", "outputs/record-keeper/card_outcomes.json")
    out_path = _resolve_under_root(root, out_rel)
    doc = _read_json(out_path, {})
    if not isinstance(doc, dict):
        doc = {}
    cards = doc.setdefault("cards", {})
    experiments = doc.setdefault("experiments", {})
    if exp_id in experiments:
        return 0
    for cid in card_ids:
        rec = cards.setdefault(cid, {
            "cited": 0, "scored": 0, "right": 0, "wrong": 0,
            "waiting": 0, "owner_approved": 0, "owner_rejected": 0,
            "tickets": [], "experiments": [],
        })
        rec["cited"] = int(rec.get("cited", 0)) + 1
        rec["scored"] = int(rec.get("scored", 0)) + 1
        if won:
            rec["right"] = int(rec.get("right", 0)) + 1
        else:
            rec["wrong"] = int(rec.get("wrong", 0)) + 1
        exps = rec.setdefault("experiments", [])
        if exp_id not in exps:
            exps.append(exp_id)
    experiments[exp_id] = {
        "source_id": exp_id,
        "card_ids": card_ids,
        "won": bool(won),
        "note": _clean_text(note),
        "recorded_at": _now_iso(),
    }
    _write_json_atomic(out_path, doc)
    return len(card_ids)


def _append_brand_recent_change(root: Path, rec: dict) -> bool:
    """Append a concise, brand-wall-safe dated entry to <root>/brand_brain/recent-changes.md."""
    rc_path = _resolve_under_root(root, "brand_brain/recent-changes.md")
    status = rec["status"]
    ctype = "Experiment Win" if status == "won" else "Experiment Loss"
    lift_txt = f" ({float(rec['lift_pct']):+.1f}% lift)" if rec.get("lift_pct") is not None else ""
    obs_txt = f" [{rec['observed_value']}]" if rec.get("observed_value") not in (None, "") else ""
    summary = _clean_text(rec.get("learnings") or rec.get("hypothesis") or rec.get("title") or "")
    if len(summary) > 160:
        summary = summary[:157].rstrip() + "..."
    desc = _clean_text(
        f"[{rec['desk']}/{rec['mutation_axis']} v{rec['version']}] {rec['title']} -> "
        f"{status.upper()}{lift_txt}{obs_txt}: {summary}"
    ).replace("|", "/")

    if hasattr(brand_brain, "append_recent_change"):
        brand_brain.append_recent_change(root, ctype, desc)
        return True
    if hasattr(brand_brain, "log_recent_change"):
        brand_brain.log_recent_change(root, ctype, desc)
        return True

    # Clean fallback matching brand_brain/recent-changes.md Change Log table format
    rc_path.parent.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    row = f"| {today} | {ctype} | {desc} |"
    if rc_path.is_file():
        txt = rc_path.read_text(encoding="utf-8", errors="replace")
    else:
        txt = (
            f"# Recent Changes: {Path(root).name}\n\n"
            f"> Last updated: {today}\n\n"
            "## Change Log\n\n"
            "| Date | Type | Description |\n"
            "|------|------|-------------|\n"
        )
    lines = txt.splitlines()
    inserted = False
    for i, ln in enumerate(lines):
        if ln.strip().startswith("|") and "date" in ln.lower() and "description" in ln.lower():
            sep = i + 1 if i + 1 < len(lines) and re.match(r"^\|\s*[-:]+\s*\|", lines[i + 1].strip()) else i
            lines.insert(sep + 1, row)
            inserted = True
            break
    if not inserted:
        lines.extend(["", "## Change Log", "", "| Date | Type | Description |", "|------|------|-------------|", row])
    rc_path.write_text(_clean_text("\n".join(lines)) + "\n", encoding="utf-8")
    return True


def _follow_up_mutations_for_winner(root: Path, rec: dict, exps: list[dict], *, count: int = 3) -> list[dict]:
    pkt = _safe_grounding_packet(root)
    already_child_axes = {
        str(e.get("mutation_axis") or "")
        for e in exps
        if e.get("parent_experiment_id") == rec["id"]
    }
    pool = [
        ax for ax in DESK_DEFAULT_AXES.get(rec["desk"], MUTATION_AXES)
        if ax != rec["mutation_axis"] and ax not in already_child_axes
    ]
    for ax in MUTATION_AXES:
        if ax != rec["mutation_axis"] and ax not in already_child_axes and ax not in pool:
            pool.append(ax)

    out: list[dict] = []
    bref = rec.get("baseline_ref") or rec["title"]
    for ax in pool[:count]:
        out.append(_build_single_var_candidate(
            root,
            desk=rec["desk"],
            mutation_axis=ax,
            baseline_ref=bref,
            baseline_source="experiment_log",
            parent_experiment_id=rec["id"],
            pkt=pkt,
            exps=exps,
            extra_cards=rec.get("grounded_cards") or [],
        ))
    return _clean_obj(out)


def record_verdict(root: Path, exp_id: str, payload: dict, by: str = "owner") -> dict:
    """Update experiment status/verdict, metrics, and learnings; trigger closed-loop hooks once per win/loss."""
    root = Path(root)
    eid = _clean_text(exp_id)
    if not eid:
        raise ValueError("Experiment id is required")
    data = dict(payload or {})
    raw_status = data.get("status") if "status" in data and data.get("status") not in (None, "") else data.get("verdict")
    status = _normalize_status(raw_status, default="")
    if not raw_status or status not in STATUSES:
        raise ValueError(f"Valid status is required ({', '.join(STATUSES)})")

    now = _now_iso()
    card_outcomes_updated = 0
    recent_change_logged = False
    next_mutations: list[dict] = []

    with _LOCK:
        exps = _load_experiments(root)
        idx = next((i for i, e in enumerate(exps) if e["id"] == eid), None)
        if idx is None:
            raise ValueError(f"Experiment not found: {eid}")

        prev = exps[idx]
        prev_status = prev.get("status")
        rec = dict(prev)
        rec["status"] = status
        rec["updated_at"] = now

        if "observed_value" in data:
            ov = data.get("observed_value")
            rec["observed_value"] = _clean_text(ov) if isinstance(ov, str) else ov
            if rec["observed_value"] == "":
                rec["observed_value"] = None
        if "sample_size" in data:
            ss = data.get("sample_size")
            rec["sample_size"] = int(ss) if ss not in (None, "") else None
        if "lift_pct" in data:
            lp = data.get("lift_pct")
            rec["lift_pct"] = round(float(lp), 2) if lp not in (None, "") else None
        if "learnings" in data or "note" in data or "notes" in data:
            lr = data.get("learnings") if "learnings" in data else (data.get("note") if "note" in data else data.get("notes"))
            rec["learnings"] = _clean_text(lr or "")
        if "grounded_cards" in data or "card_ids" in data:
            rec["grounded_cards"] = _extract_card_ids(
                data.get("grounded_cards") if "grounded_cards" in data else data.get("card_ids"),
                rec.get("title", ""),
                rec.get("hypothesis", ""),
                rec.get("learnings", ""),
            )

        if status in ("won", "lost", "inconclusive"):
            rec["decided_at"] = _clean_text(data.get("decided_at") or "") or prev.get("decided_at") or now
            rec["decided_by"] = _clean_text(by or "owner")

        is_win_loss_transition = (
            status in ("won", "lost")
            and prev_status != status
            and not bool(prev.get("decision_logged"))
        )

        if is_win_loss_transition:
            if rec.get("grounded_cards") and not prev.get("card_outcomes_recorded"):
                card_outcomes_updated = _record_card_outcomes_compat(
                    root,
                    rec["grounded_cards"],
                    won=(status == "won"),
                    exp_id=eid,
                    note=rec.get("learnings") or rec.get("title") or "",
                )
                rec["card_outcomes_recorded"] = True
            if not prev.get("recent_change_logged"):
                recent_change_logged = _append_brand_recent_change(root, rec)
                rec["recent_change_logged"] = recent_change_logged
            rec["decision_logged"] = True

        rec = _normalize_record(rec)
        exps[idx] = rec
        _save_experiments(root, exps)
        _append_event(root, {
            "at": now,
            "event_type": f"verdict_{status}" if status in ("won", "lost", "inconclusive") else "status_updated",
            "experiment_id": rec["id"],
            "previous_status": prev_status,
            "status": rec["status"],
            "observed_value": rec.get("observed_value"),
            "sample_size": rec.get("sample_size"),
            "lift_pct": rec.get("lift_pct"),
            "card_outcomes_updated": card_outcomes_updated,
            "recent_change_logged": recent_change_logged,
            "by": _clean_text(by or "owner"),
        })

    if status == "won":
        next_mutations = _follow_up_mutations_for_winner(root, rec, exps, count=3)

    return _clean_obj({
        "ok": True,
        "experiment": rec,
        "card_outcomes_updated": card_outcomes_updated,
        "recent_change_logged": recent_change_logged,
        "next_mutations": next_mutations,
    })


def iterate_from_winner(root: Path, parent_id: str, *, mutation_axis: str = "", by: str = "owner") -> dict:
    """Create a child draft (v+1) keeping the winning baseline_ref constant and changing 1 mutation_axis."""
    root = Path(root)
    pid = _clean_text(parent_id)
    if not pid:
        raise ValueError("parent_id is required")

    exps = _load_experiments(root)
    parent = next((e for e in exps if e["id"] == pid), None)
    if parent is None:
        raise ValueError(f"Parent experiment not found: {pid}")
    if parent.get("status") != "won":
        raise ValueError("Only a 'won' experiment can be iterated as a winning baseline")

    desk = parent["desk"]
    raw_ax = _clean_text(mutation_axis)
    if raw_ax:
        chosen_axis = _normalize_axis(raw_ax, allow_empty_default=False)
    else:
        tried_axes = {
            str(e.get("mutation_axis") or "")
            for e in exps
            if e.get("parent_experiment_id") == pid
        }
        candidates = [
            ax for ax in DESK_DEFAULT_AXES.get(desk, MUTATION_AXES)
            if ax != parent["mutation_axis"] and ax not in tried_axes
        ]
        if not candidates:
            candidates = [ax for ax in MUTATION_AXES if ax != parent["mutation_axis"]]
        chosen_axis = candidates[0] if candidates else "offer_framing"

    next_v = int(parent.get("version") or 1) + 1
    baseline_ref = _clean_text(parent.get("baseline_ref") or parent.get("title"))
    base_title = _strip_version_suffix(parent["title"])
    axis_lbl = AXIS_LABELS.get(chosen_axis, chosen_axis)
    child_title = _clean_text(f"{base_title} (v{next_v}: {axis_lbl})")
    child_hyp = _clean_text(
        f"Keeping winning baseline '{baseline_ref}' constant, mutate only {axis_lbl} "
        f"to outperform v{parent.get('version') or 1} on {DESK_LABELS.get(desk, desk)}."
    )

    created = create_experiment(
        root,
        {
            "title": child_title,
            "hypothesis": child_hyp,
            "desk": desk,
            "mutation_axis": chosen_axis,
            "status": "draft",
            "parent_experiment_id": pid,
            "baseline_ref": baseline_ref,
            "metric_name": parent.get("metric_name") or "ROAS",
            "grounded_cards": parent.get("grounded_cards") or [],
            "grounded_sources": _dedupe_strs([*(parent.get("grounded_sources") or []), "experiment_log"]),
        },
        by=by,
    )
    child = created["experiment"]
    return _clean_obj({
        "ok": True,
        "experiment": child,
        "navigate_hash": child.get("navigate_hash") or DESK_NAV_HASH.get(desk, "#today"),
    })


# ------------------------------------------------------------------ Hub & Lineage Aggregation

def _build_lineage_trees(exps: list[dict]) -> tuple[list[dict], int]:
    """Group experiments by lineage_root_id into ordered chains & recursive trees."""
    if not exps:
        return [], 0

    by_id = {e["id"]: e for e in exps}
    groups: dict[str, list[dict]] = {}
    for e in exps:
        rid = str(e.get("lineage_root_id") or e["id"])
        groups.setdefault(rid, []).append(e)

    trees: list[dict] = []
    global_max_depth = 0

    for rid, members in groups.items():
        members_sorted = sorted(members, key=lambda x: (int(x.get("version") or 1), str(x.get("created_at") or ""), x["id"]))
        root_node_rec = by_id.get(rid) or members_sorted[0]
        children_map: dict[str, list[dict]] = {}
        for m in members_sorted:
            pid = m.get("parent_experiment_id")
            if pid and pid != m["id"]:
                children_map.setdefault(pid, []).append(m)

        def _make_tree(node: dict, depth: int) -> tuple[dict, int]:
            kids = children_map.get(node["id"]) or []
            built_kids = []
            deepest = depth
            for k in kids:
                kn, kd = _make_tree(k, depth + 1)
                built_kids.append(kn)
                if kd > deepest:
                    deepest = kd
            return {
                "id": node["id"],
                "title": node["title"],
                "version": node["version"],
                "desk": node["desk"],
                "mutation_axis": node["mutation_axis"],
                "status": node["status"],
                "baseline_ref": node.get("baseline_ref") or "",
                "probability_score": node.get("probability_score"),
                "lift_pct": node.get("lift_pct"),
                "observed_value": node.get("observed_value"),
                "children": built_kids,
            }, deepest

        tree_root, tree_depth = _make_tree(root_node_rec, 1)
        max_ver = max(int(m.get("version") or 1) for m in members_sorted)
        effective_depth = max(tree_depth, max_ver)
        if effective_depth > global_max_depth:
            global_max_depth = effective_depth

        latest = max(members_sorted, key=lambda x: (int(x.get("version") or 1), str(x.get("updated_at") or "")))
        won_n = sum(1 for m in members_sorted if m.get("status") == "won")
        trees.append({
            "lineage_root_id": rid,
            "title": root_node_rec["title"],
            "desk": root_node_rec["desk"],
            "desk_label": DESK_LABELS.get(root_node_rec["desk"], root_node_rec["desk"]),
            "baseline_ref": root_node_rec.get("baseline_ref") or root_node_rec["title"],
            "depth": effective_depth,
            "max_version": max_ver,
            "total_nodes": len(members_sorted),
            "won_count": won_n,
            "latest_status": latest["status"],
            "updated_at": latest.get("updated_at") or "",
            "chain": [
                {
                    "id": m["id"],
                    "version": m["version"],
                    "title": m["title"],
                    "desk": m["desk"],
                    "mutation_axis": m["mutation_axis"],
                    "mutation_axis_label": AXIS_LABELS.get(m["mutation_axis"], m["mutation_axis"]),
                    "status": m["status"],
                    "parent_experiment_id": m.get("parent_experiment_id"),
                    "baseline_ref": m.get("baseline_ref") or "",
                    "probability_score": m.get("probability_score"),
                    "lift_pct": m.get("lift_pct"),
                    "observed_value": m.get("observed_value"),
                }
                for m in members_sorted
            ],
            "root_node": tree_root,
        })

    trees.sort(
        key=lambda t: (int(t["depth"]), int(t["won_count"]), str(t.get("updated_at") or "")),
        reverse=True,
    )
    return _clean_obj(trees), global_max_depth


def _axis_win_rates(exps: list[dict]) -> list[dict]:
    stats: dict[str, dict] = {}
    for e in exps:
        ax = e.get("mutation_axis") or "hook"
        row = stats.setdefault(ax, {
            "mutation_axis": ax,
            "label": AXIS_LABELS.get(ax, ax),
            "total": 0,
            "running": 0,
            "won": 0,
            "lost": 0,
            "inconclusive": 0,
        })
        row["total"] += 1
        st = e.get("status")
        if st in ("running", "won", "lost", "inconclusive"):
            row[st] += 1
    out = []
    for row in stats.values():
        decided = row["won"] + row["lost"]
        row["decided"] = decided
        row["win_rate_pct"] = round(row["won"] * 100.0 / decided, 1) if decided > 0 else None
        out.append(row)
    out.sort(key=lambda r: (-(r["win_rate_pct"] if r["win_rate_pct"] is not None else -1.0), -r["won"], -r["total"], r["mutation_axis"]))
    return _clean_obj(out)


def _top_rag_cards(root: Path, exps: list[dict], mutations: list[dict]) -> list[dict]:
    try:
        outcomes = card_outcomes.load_outcomes(root)
    except Exception:
        outcomes = {}

    # Optional card title/topic enrichment via desk_rag (lazy + graceful fallback)
    card_meta: dict[str, dict] = {}
    for m in mutations:
        for cd in m.get("grounded_card_details") or []:
            if isinstance(cd, dict) and cd.get("id"):
                card_meta[cd["id"]] = cd

    rows: list[dict] = []
    seen: set[str] = set()
    cited_anywhere = set()
    for e in exps:
        for cid in e.get("grounded_cards") or []:
            cited_anywhere.add(cid)
    for m in mutations:
        for cid in m.get("grounded_cards") or []:
            cited_anywhere.add(cid)

    for cid, rec in outcomes.items():
        if not isinstance(rec, dict):
            continue
        cited = int(rec.get("cited", 0))
        scored = int(rec.get("scored", 0))
        right = int(rec.get("right", 0))
        wrong = int(rec.get("wrong", 0))
        if cited == 0 and scored == 0 and right == 0 and wrong == 0:
            continue
        meta = card_meta.get(cid, {})
        decided = right + wrong
        seen.add(cid)
        rows.append({
            "id": cid,
            "title": meta.get("title") or cid,
            "claim": meta.get("claim") or "",
            "topic": meta.get("topic") or "",
            "cited": cited,
            "scored": scored,
            "right": right,
            "wrong": wrong,
            "win_rate_pct": round(right * 100.0 / decided, 1) if decided > 0 else None,
            "weight": round((right + 1.0) / (decided + 2.0) + 0.5, 3),
        })

    for cid in sorted(cited_anywhere):
        if cid in seen:
            continue
        meta = card_meta.get(cid, {})
        rows.append({
            "id": cid,
            "title": meta.get("title") or cid,
            "claim": meta.get("claim") or "",
            "topic": meta.get("topic") or "",
            "cited": 0,
            "scored": 0,
            "right": 0,
            "wrong": 0,
            "win_rate_pct": None,
            "weight": 1.0,
        })

    rows.sort(key=lambda r: (-int(r["scored"]), -int(r["right"]), -float(r["weight"]), r["id"]))
    return _clean_obj(rows[:15])


def get_experiment_hub(root: Path) -> dict:
    """Return the complete Recursive Experimentation Hub payload."""
    root = Path(root)
    exps = _load_experiments(root)
    proven_winners = _discover_proven_winners(root)
    ranked_next = suggest_next_mutations(root, limit=8)
    trees, max_depth = _build_lineage_trees(exps)
    axis_rates = _axis_win_rates(exps)
    top_cards = _top_rag_cards(root, exps, ranked_next)

    won = sum(1 for e in exps if e.get("status") == "won")
    lost = sum(1 for e in exps if e.get("status") == "lost")
    running = sum(1 for e in exps if e.get("status") == "running")
    draft = sum(1 for e in exps if e.get("status") == "draft")
    inconclusive = sum(1 for e in exps if e.get("status") == "inconclusive")
    paused = sum(1 for e in exps if e.get("status") == "paused")
    decided = won + lost

    return _clean_obj({
        "as_of": _now_iso(),
        "desks": list(DESKS),
        "mutation_axes": list(MUTATION_AXES),
        "statuses": list(STATUSES),
        "desk_meta": [
            {"id": d, "label": DESK_LABELS[d], "navigate_hash": DESK_NAV_HASH[d]}
            for d in DESKS
        ],
        "axis_meta": [
            {"id": a, "label": AXIS_LABELS[a]}
            for a in MUTATION_AXES
        ],
        "summary": {
            "total": len(exps),
            "draft": draft,
            "running": running,
            "won": won,
            "lost": lost,
            "inconclusive": inconclusive,
            "paused": paused,
            "decided_count": decided,
            "win_rate_pct": round(won * 100.0 / decided, 1) if decided > 0 else 0.0,
            "max_lineage_depth": max_depth,
            "won_count": won,
            "proven_winners_count": len(proven_winners),
        },
        "proven_winners": proven_winners,
        "ranked_next_mutations": ranked_next,
        "experiments": sorted(exps, key=lambda e: (str(e.get("updated_at") or ""), str(e.get("created_at") or "")), reverse=True),
        "lineage_trees": trees,
        "axis_win_rates": axis_rates,
        "top_rag_cards": top_cards,
    })
