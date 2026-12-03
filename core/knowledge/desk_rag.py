"""Multi-domain Playbook Card retrieval and library summary for Ecommerce OS desks.

Maps each operational desk to its relevant playbook domain folders, enforces Brand Brain
hard-filtering (`spend_tier`, `conversion_volume`, `aov_tier`, `market`, `cash`, `team`),
weights hits by authority, era freshness, skill alignment, and brand track record, and
formats clean, em-dash-free citations and prompt blocks.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import date
from pathlib import Path

from core.knowledge.card_outcomes import load_outcomes
from core.knowledge.card_retriever import (
    DOMAIN_DIRS,
    Retriever,
    _resolve_domain_paths,
    brand_filter,
    load_cards,
    load_cards_for,
    outcome_weight,
)

EM_DASH = "\u2014"

DESK_DOMAINS: dict[str, list[str] | str] = {
    "creative": ["creative", "meta"],
    "landing_cro": ["landing_cro"],
    "google_ads": ["google_ads", "landing_cro"],
    "seo_aeo": ["seo_aeo", "landing_cro"],
    "retention": ["email_sms", "landing_cro"],
    "meta": ["meta"],
    "experiment": "all",
    "all": "all",
}


def _strip_em_dashes(text: str) -> str:
    """Replace any Unicode em dash cleanly with ASCII punctuation."""
    s = str(text or "")
    if EM_DASH not in s:
        return s
    s = re.sub(r"(?<=\|)[ \t]*\u2014[ \t]*(?=\|)", " - ", s)
    s = re.sub(r"^[ \t]*\u2014[ \t]*", "- ", s, flags=re.M)
    s = re.sub(r"(?<=\S)[ \t]*\u2014[ \t]*(?=\S)", " - ", s)
    s = re.sub(r"[ \t]*\u2014[ \t]*", " - ", s)
    return s.replace(EM_DASH, "-")


def _clean_obj(obj):
    if isinstance(obj, str):
        return _strip_em_dashes(obj)
    if isinstance(obj, list):
        return [_clean_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    return obj


def _resolve_domains(desk: str) -> tuple[str, list[str] | str, list[str]]:
    desk_key = str(desk or "").strip().lower()
    if desk_key not in DESK_DOMAINS:
        raise ValueError(f"Unknown desk '{desk}'. Expected one of: {', '.join(DESK_DOMAINS)}")
    spec = DESK_DOMAINS[desk_key]
    domain_list = list(DOMAIN_DIRS.keys()) if spec == "all" else list(spec)
    return desk_key, spec, domain_list


def _load_brain(root: str | Path | None) -> dict:
    if not root:
        return {}
    p = Path(root) / "brand_brain.json"
    if not p.exists():
        return {}
    try:
        loaded = json.loads(p.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


# Built retrievers, reused while nothing they were built from has changed: the card files (path, change time, size),
# the brand's filter, its card outcomes and the day (cards age by date). A desk page asks for several at once.
_RETR_CACHE: dict = {}
_RETR_LOCK = threading.Lock()
_RETR_MAX = 16


def _card_files(root_path: Path | None, domains) -> tuple:
    paths = list(_resolve_domain_paths(domains))
    if root_path is not None:
        paths.append(root_path / "knowledge" / "expert_cards.jsonl")
    sig = []
    for p in paths:
        try:
            st = p.stat()
            sig.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((str(p), None, None))
    return tuple(sig)


def _retriever(root_path: Path | None, domains, brain: dict, outcomes: dict) -> Retriever:
    key = (str(root_path), json.dumps(domains), _card_files(root_path, domains),
           json.dumps(brand_filter(brain), sort_keys=True, default=str),
           json.dumps(outcomes, sort_keys=True, default=str), date.today().isoformat())
    with _RETR_LOCK:
        r = _RETR_CACHE.get(key)
    if r is None:
        r = Retriever(load_cards_for(root_path, domains=domains), brain, outcomes=outcomes, embedder=None)
        with _RETR_LOCK:
            while len(_RETR_CACHE) >= _RETR_MAX:
                _RETR_CACHE.pop(next(iter(_RETR_CACHE)))
            _RETR_CACHE[key] = r
    return r


def _format_prompt_block(
    desk_key: str,
    domain_list: list[str],
    query: str,
    stats: dict,
    cards: list[dict],
) -> str:
    if not cards:
        return _strip_em_dashes(
            f"No matching playbook cards found for desk '{desk_key}' "
            f"(domains: {', '.join(domain_list)}; query: '{query}')."
        )
    lines = [
        f"Playbook Guidance | Desk: {desk_key} | Domains: {', '.join(domain_list)} | "
        f"Brand-fit: {stats.get('fit_brand', 0)}/{stats.get('library', 0)}"
    ]
    for c in cards:
        lines.append(
            f"- [{c['id']}] {c['title']} (tier {c['authority_tier']}, topic: {c['topic']}, "
            f"score: {c['score']}): {c['claim']}"
        )
        lines.append(f"  Guidance: {c['body']}")
        if c.get("steps"):
            steps_txt = "; ".join(f"{i}. {s}" for i, s in enumerate(c["steps"], 1))
            lines.append(f"  Steps: {steps_txt}")
        if c.get("exceptions"):
            lines.append(f"  Exceptions: {'; '.join(c['exceptions'])}")
        tr = c.get("track_record")
        if tr and (tr.get("scored") or tr.get("cited")):
            lines.append(
                f"  Brand track record: cited {tr.get('cited', 0)}, "
                f"right {tr.get('right', 0)}, wrong {tr.get('wrong', 0)}"
            )
    return _strip_em_dashes("\n".join(lines))


def retrieve_for_desk(
    root: str | Path,
    desk: str,
    query: str,
    *,
    skill: str | None = None,
    topic: str | None = None,
    limit: int = 6,
) -> dict:
    """Retrieve Brand-Brain-filtered Playbook Cards for a desk and query."""
    desk_key, domain_arg, domain_list = _resolve_domains(desk)
    clean_query = _strip_em_dashes(str(query or "")).strip()
    root_path = Path(root) if root else None

    brain = _load_brain(root_path)
    outcomes = load_outcomes(root_path) if root_path else {}
    retr = _retriever(root_path, domain_arg, brain, outcomes)
    k = max(0, int(limit))
    pool_k = len(retr.cards) if k > 0 else 0
    hits = (
        retr.search(clean_query, skill=skill, topic=topic, k=pool_k, include_possible=True)
        if (k > 0 and clean_query)
        else []
    )

    if hits:
        max_bm25 = max((float(h.get("bm25") or 0.0) for h in hits), default=0.0) or 1.0
        for h in hits:
            raw_card = retr.by_id.get(h["id"], {})
            weight = retr._weight(raw_card, skill)
            lex_norm = float(h.get("bm25") or 0.0) / max_bm25
            desk_score = lex_norm * weight
            h["_desk_rank"] = desk_score
            h["score"] = round(desk_score, 5)
        hits.sort(key=lambda h: (-h["_desk_rank"], -float(h.get("bm25") or 0.0), h["id"]))

    cleaned_cards: list[dict] = []
    for h in hits[:k]:
        raw = retr.by_id.get(h["id"], {})
        item = dict(h)
        item.pop("_desk_rank", None)
        for extra_key in ("card_type", "steps", "exceptions", "numbers", "modules", "rights"):
            if extra_key in raw:
                item[extra_key] = raw[extra_key]
        cleaned_cards.append(_clean_obj(item))

    citations = [
        _clean_obj(
            {
                "id": c["id"],
                "title": c["title"],
                "claim": c["claim"],
                "topic": c["topic"],
                "skill": c["skill"],
                "authority_tier": c["authority_tier"],
                "score": c["score"],
                "source_title": (c.get("source") or {}).get("title") or "",
                "source_url": (c.get("source") or {}).get("url") or "",
            }
        )
        for c in cleaned_cards
    ]

    stats = _clean_obj({**retr.stats(), "returned": len(cleaned_cards)})
    prompt_block = _format_prompt_block(desk_key, domain_list, clean_query, stats, cleaned_cards)

    return {
        "ok": True,
        "desk": desk_key,
        "domains": domain_list,
        "query": clean_query,
        "brand_filter": _clean_obj(retr.filter),
        "stats": stats,
        "cards": cleaned_cards,
        "citations": citations,
        "prompt_block": prompt_block,
    }


def library_summary(root: str | Path | None = None) -> dict:
    """Summarize total cards, domain counts, Brand Brain fit/reject counts, tiers, and top outcomes."""
    root_path = Path(root) if root else None
    domain_counts: dict[str, int] = {}
    for domain_name in DOMAIN_DIRS:
        domain_counts[domain_name] = len(load_cards(domains=domain_name))

    all_cards = load_cards_for(root_path, domains="all") if root_path else load_cards(domains="all")
    brain = _load_brain(root_path)
    outcomes = load_outcomes(root_path) if root_path else {}
    retr = (_retriever(root_path, "all", brain, outcomes) if root_path
            else Retriever(all_cards, brain, outcomes=outcomes, embedder=None))

    tier_counts = {"1": 0, "2": 0, "3": 0}
    for c in all_cards:
        t = str(c.get("authority_tier", 3))
        tier_counts[t] = tier_counts.get(t, 0) + 1

    top_outcomes: list[dict] = []
    for cid, rec in outcomes.items():
        if not isinstance(rec, dict):
            continue
        cited = int(rec.get("cited", 0))
        scored = int(rec.get("scored", 0))
        right = int(rec.get("right", 0))
        wrong = int(rec.get("wrong", 0))
        if cited == 0 and scored == 0 and right == 0 and wrong == 0:
            continue
        top_outcomes.append(
            {
                "id": _strip_em_dashes(cid),
                "cited": cited,
                "scored": scored,
                "right": right,
                "wrong": wrong,
                "weight": round(outcome_weight(rec), 4),
            }
        )
    top_outcomes.sort(key=lambda r: (-r["scored"], -r["right"], -r["cited"], r["id"]))

    return {
        "ok": True,
        "total_cards": len(all_cards),
        "domains": domain_counts,
        "fit_brand": len(retr.cards),
        "filtered_out": len(retr.rejected),
        "tier_counts": tier_counts,
        "top_outcomes": top_outcomes[:15],
    }
