"""Answer scoring for the AEO desk: named vs recommended vs own site cited.

Adapted from the openaeo scorer (skills/openaeo/scripts/score_answers.py, https://github.com/wespreadjam/openaeo).
MIT License. Copyright (c) 2026 openaeo contributors. Full notice: knowledge/playbooks/seo_aeo/OPENAEO_LICENSE.

What it does, for one AI answer:
  - finds which tracked brands it names, in the order it first names them (links and "(site.com)" labels do not count)
  - guesses which brands it actually recommends, in order (the owner can confirm or fix the list)
  - says whether it cites the brand's own site, and which domains it cites
  - skips a brand mention in a sentence that is about another company with the same name
And for a set of answers: named, recommended and own-site-cited rates on neutral questions only (questions that do not
name the brand), position ("2 of 5"), first place, share of voice, questions nobody wins ("up for grabs"), brands the
owner is not tracking, and one suggested reason for every question the brand lost.

Pure functions. No network, no files.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

QUESTION_TYPES: tuple[str, ...] = ("best", "persona", "alternatives", "vs", "price", "howto")
NEAR_BUYING_TYPES: frozenset[str] = frozenset({"alternatives", "vs", "price"})

LOST_REASONS: dict[str, str] = {
    "wrong_facts": "Wrong facts",
    "open_ground": "Up for grabs",
    "cited_not_picked": "Cited, not picked",
    "named_not_picked": "Named, not picked",
    "not_in_running": "Not in the running",
}
LOST_REASON_FIX: dict[str, str] = {
    "wrong_facts": "Fix the wrong fact on the page the answer took it from.",
    "open_ground": "No brand is recommended yet. Publish the clearest answer to this exact question.",
    "cited_not_picked": "The answer reads your page but picks others. Say who it is for, the price and how it compares at the top of that page.",
    "named_not_picked": "The answer knows you but picks others. Find the reason it gives and answer it on your site and on the pages it cites.",
    "not_in_running": "You are not named. Get onto the pages it cites (lists, reviews, forums) or build the page type it cites.",
}

URL_RE = re.compile(r"https?://[^\s)\]>\"'<]+")
# Inline citation labels such as "(brand.com)" or "[blog.site.com/post]": a citation, not a name.
LABEL_RE = re.compile(r"[(\[]\s*((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,})(?:/[^\s)\]]*)?\s*[)\]]", re.I)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")
LIST_LINE = re.compile(r"^\s*(?:\d+[.)]|[-*•]|#{1,4})\s+|^\s*\*\*[^*]{2,80}\*\*")

PICK_CUES = (
    "recommend", "best", "top pick", "top choice", "go with", "try ", "consider", "worth", "great", "good choice",
    "good option", "stands out", "favourite", "favorite", "pick", "solid", "popular", "loved", "known for", "leads",
    "ideal", "excellent", "reliable", "trusted",
)
AVOID_CUES = (
    "avoid", "skip ", "steer clear", "not recommend", "wouldn't recommend", "would not recommend", "don't buy",
    "do not buy", "stay away", "complaints", "overpriced", "worse", "not worth", "poor quality", "be careful",
)


def name_pattern(name: str) -> re.Pattern:
    return re.compile(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", re.I)


def host_of(value: str) -> str:
    v = (value or "").strip().lower()
    v = re.sub(r"^[a-z][a-z0-9+.-]*://", "", v)
    v = v.split("/")[0].split("@")[-1].split(":")[0]
    return v[4:] if v.startswith("www.") else v


def owned_by(domain: str, owner_host: str) -> bool:
    return bool(owner_host) and (domain == owner_host or domain.endswith("." + owner_host))


def _sentence_at(text: str, pos: int) -> str:
    start = 0
    for m in SENTENCE_END.finditer(text):
        if m.end() <= pos:
            start = m.end()
        elif m.start() >= pos:
            return text[start:m.start()]
    return text[start:]


def _line_at(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text[start:end if end >= 0 else len(text)]


def confusable_terms(entries) -> list[str]:
    """Other companies with the same name: plain names, or {"name", "terms"} objects."""
    terms: list[str] = []
    for e in entries or []:
        if isinstance(e, str):
            terms.append(e)
        elif isinstance(e, dict):
            terms += [str(e.get("name") or ""), str(e.get("domain") or "")] + [str(t) for t in (e.get("terms") or [])]
    return [t.strip().lower() for t in terms if t and t.strip()]


def tracked_brands(brand_name: str, aliases: list[str], competitors: list[dict]) -> dict[str, list[str]]:
    """{display name: [name and aliases]} with the brand first."""
    out: dict[str, list[str]] = {}
    brand_terms = [brand_name] + [a for a in aliases or [] if a and "." not in a]
    out[brand_name] = [t for t in dict.fromkeys(brand_terms) if len(t) >= 3]
    for c in competitors or []:
        nm = str(c.get("name") or "").strip()
        if not nm or nm.lower() == brand_name.lower():
            continue
        terms = [nm] + [str(a) for a in (c.get("aliases") or []) if a]
        out[nm] = [t for t in dict.fromkeys(terms) if len(t) >= 3]
    return out


def _prose(text: str) -> tuple[str, list[str]]:
    """Blank out URLs and citation labels, so "brand.com/..." and "(brand.com)" do not count as naming a brand."""
    prose = URL_RE.sub(lambda m: " " * len(m.group(0)), text)
    labels = [m.group(1) for m in LABEL_RE.finditer(prose)]
    prose = LABEL_RE.sub(lambda m: " " * len(m.group(0)), prose)
    return prose, labels


def score_answer(
    answer: str,
    *,
    query: str,
    qtype: str,
    brand_name: str,
    tracked: dict[str, list[str]],
    owned_hosts: set[str] | list[str],
    extra_names: list[str] | None = None,
    not_me_terms: list[str] | None = None,
    cited_urls: list[str] | None = None,
) -> dict:
    """Score one answer. `tracked` comes from tracked_brands(); `extra_names` are other brand-like names found in the
    answer (they can be recommended too, which is how untracked rivals show up)."""
    text = str(answer or "")
    prose, labels = _prose(text)
    not_me = [t for t in (not_me_terms or []) if t]
    q_low = str(query or "").lower()

    candidates: dict[str, list[str]] = dict(tracked)
    tracked_lower = {t.lower() for terms in tracked.values() for t in terms}
    for nm in extra_names or []:
        n = str(nm or "").strip()
        if len(n) >= 3 and n.lower() not in tracked_lower and n not in candidates:
            candidates[n] = [n]

    first_named: dict[str, int] = {}
    first_pick: dict[str, int] = {}
    skipped: list[str] = []
    for name, terms in candidates.items():
        for term in terms:
            for m in name_pattern(term).finditer(prose):
                sent = _sentence_at(prose, m.start())
                s_low = sent.lower()
                if name == brand_name and any(t in s_low for t in not_me):
                    skipped.append(sent.strip()[:140])
                    continue
                first_named[name] = min(first_named.get(name, m.start()), m.start())
                # In "alternatives to X" or "brands like X", X itself is named but not recommended.
                if qtype == "alternatives" and term.lower() in q_low:
                    continue
                line = _line_at(prose, m.start())
                in_list = bool(LIST_LINE.match(line))
                picked = in_list or any(c in s_low for c in PICK_CUES)
                avoided = any(c in s_low for c in AVOID_CUES)
                if picked and not avoided:
                    first_pick[name] = min(first_pick.get(name, m.start()), m.start())

    named_tracked = sorted((n for n in first_named if n in tracked), key=first_named.get)
    recommended = sorted(first_pick, key=first_pick.get)

    urls = sorted({u.rstrip(".,;:") for u in URL_RE.findall(text)} | {u for u in (cited_urls or []) if u})
    domains = sorted({host_of(u) for u in urls if host_of(u)} | {host_of(lb) for lb in labels})
    owned = {host_of(h) for h in owned_hosts or [] if h}
    own_cited = any(owned_by(d, oh) for d in domains for oh in owned)

    brand_named = brand_name in first_named
    return {
        "brand_mentioned": brand_named,
        "named_in_order": named_tracked,
        "mention_rank": (named_tracked.index(brand_name) + 1) if brand_named else None,
        "recommended_guess": recommended,
        "own_site_cited": own_cited,
        "cited_domains": domains,
        "searched": bool(urls or labels),
        "skipped_other_company": skipped[:5],
    }


def effective_recommended(r: dict) -> list[str]:
    """The owner's list when they confirmed one, else the guess."""
    if r.get("recommended_confirmed") and isinstance(r.get("recommended"), list):
        return list(r["recommended"])
    return list(r.get("recommended_guess") or [])


def label_for(r: dict, brand_name: str) -> str:
    if brand_name in effective_recommended(r):
        return "recommended"
    return "named" if r.get("brand_mentioned") else "not_named"


def suggest_lost_reason(r: dict, brand_name: str, has_wrong_fact: bool) -> str | None:
    """One reason per lost neutral answer. None when the brand was recommended."""
    recs = effective_recommended(r)
    if brand_name in recs:
        return None
    if has_wrong_fact and r.get("brand_mentioned"):
        return "wrong_facts"
    if not recs:
        return "open_ground"
    if r.get("own_site_cited"):
        return "cited_not_picked"
    if r.get("brand_mentioned"):
        return "named_not_picked"
    return "not_in_running"


def scored_rows(results: list[dict]) -> list[dict]:
    """Measured answers to neutral questions, first sample only. Every headline number comes from these."""
    return [
        r for r in results or []
        if r.get("status") == "measured" and r.get("kind", "neutral") == "neutral" and int(r.get("sample") or 1) == 1
    ]


def _pct(k: int, n: int) -> float | None:
    return round(100.0 * k / n, 1) if n else None


def _rates(rows: list[dict], brand_name: str) -> dict:
    n = len(rows)
    named = sum(1 for r in rows if r.get("brand_mentioned"))
    rec = sum(1 for r in rows if brand_name in effective_recommended(r))
    cited = sum(1 for r in rows if r.get("own_site_cited"))
    return {
        "answers": n,
        "named": named, "named_rate": _pct(named, n),
        "recommended": rec, "recommended_rate": _pct(rec, n),
        "cited": cited, "cited_rate": _pct(cited, n),
    }


def summarize(results: list[dict], brand_name: str, tracked_names: list[str]) -> dict:
    rows = scored_rows(results)
    base = _rates(rows, brand_name)
    tracked_set = {t.lower() for t in tracked_names}

    positions: list[str] = []
    first_place = 0
    sov: Counter = Counter()
    untracked: Counter = Counter()
    up_for_grabs: list[dict] = []
    lost: Counter = Counter()
    lost_examples: dict[str, str] = {}
    confirmed = 0
    for r in rows:
        recs = effective_recommended(r)
        if r.get("recommended_confirmed"):
            confirmed += 1
        for b in dict.fromkeys(recs):
            sov[b] += 1
            if b.lower() not in tracked_set:
                untracked[b] += 1
        if brand_name in recs:
            positions.append(f"{recs.index(brand_name) + 1} of {len(recs)}")
            if recs[0] == brand_name:
                first_place += 1
        if not recs:
            up_for_grabs.append({"query_id": r.get("query_id"), "query": r.get("query"), "engine": r.get("engine")})
        reason = r.get("lost_reason")
        if reason:
            lost[reason] += 1
            lost_examples.setdefault(reason, str(r.get("query") or ""))

    total_recs = sum(sov.values())
    share = [
        {"name": b, "count": c, "pct": round(100.0 * c / total_recs, 1)}
        for b, c in sov.most_common()
    ] if total_recs else []

    def _split(field: str) -> dict:
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            groups[str(r.get(field) or "untagged")].append(r)
        return {k: _rates(v, brand_name) for k, v in sorted(groups.items())}

    samples: dict[tuple, list[dict]] = defaultdict(list)
    for r in results or []:
        if r.get("status") == "measured" and r.get("kind", "neutral") == "neutral":
            samples[(r.get("query_id"), r.get("engine"))].append(r)
    spread = []
    for (qid, eng), rs in samples.items():
        if len(rs) > 1:
            spread.append({
                "query_id": qid, "engine": eng, "query": rs[0].get("query"), "of": len(rs),
                "named": sum(1 for x in rs if x.get("brand_mentioned")),
                "recommended": sum(1 for x in rs if brand_name in effective_recommended(x)),
            })

    return {
        **base,
        "first_place": first_place,
        "positions": positions,
        "share_of_voice": share,
        "brand_share_pct": next((s["pct"] for s in share if s["name"] == brand_name), 0.0 if share else None),
        "up_for_grabs": up_for_grabs,
        "lost_reasons": {k: lost.get(k, 0) for k in LOST_REASONS},
        "lost_examples": lost_examples,
        "by_engine": _split("engine"),
        "by_type": _split("type"),
        "by_words": _split("words"),
        "untracked": [{"name": b, "count": c} for b, c in untracked.most_common() if c >= 2],
        "lists_confirmed": confirmed,
        "searched": sum(1 for r in rows if r.get("searched")),
        "sample_spread": spread,
    }


def two_proportion_p(k1: int, n1: int, k2: int, n2: int) -> float | None:
    """Two-sided p-value that two rates out of different runs differ only by chance."""
    if not n1 or not n2:
        return None
    p = (k1 + k2) / (n1 + n2)
    if p in (0.0, 1.0):
        return 1.0
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 1.0
    z = abs(k1 / n1 - k2 / n2) / se
    return round(math.erfc(z / math.sqrt(2)), 4)
