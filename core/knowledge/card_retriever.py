"""Playbook Card retrieval: hard filter on the brand's scale first, then rank.

Order of operations (never skipped):
1. HARD FILTER on applies_when against the Brand Brain: spend tier, weekly conversions,
   AOV tier, market. A card written for a $500k/month account never reaches a ₹5L/month
   brand, however well its words match.
2. Rank the survivors by BM25 text match, then weight by authority (founder rules >
   practitioner with evidence > general), platform era freshness, a boost when the
   card's skill is the asking skill, and the card's track record on this brand (how often the
   tickets that cited it turned out right; see core/knowledge/card_outcomes.py).
   How many come back is set by the scores (core/engine/select.knee), not a fixed count.
3. Return cards with the reason they matched, so the model cites them and the owner can
   see why advice applied.

Search is hybrid: BM25 for exact words (numbers, Meta terms) and Gemini embeddings for meaning
("festive season" finds the BFCM and pre-season cards). See Retriever for how the two agree.

Usage:
    python -m core.knowledge.card_retriever "when to kill a new creative" --brand clients/brand-01 --skill decision-planner -k 5
"""

from __future__ import annotations

import argparse
import json
import math
import re
import threading
from collections import Counter
from pathlib import Path

from core.engine.select import knee

REPO = Path(__file__).resolve().parents[2]
PLAYBOOKS_DIR = REPO / "knowledge" / "playbooks"
LIBRARY = PLAYBOOKS_DIR / "meta"
DOMAIN_DIRS: dict[str, Path] = {
    "meta": PLAYBOOKS_DIR / "meta",
    "creative": PLAYBOOKS_DIR / "creative",
    "landing_cro": PLAYBOOKS_DIR / "landing_cro",
    "google_ads": PLAYBOOKS_DIR / "google_ads",
    "seo_aeo": PLAYBOOKS_DIR / "seo_aeo",
    "email_sms": PLAYBOOKS_DIR / "email_sms",
}

ERA_WEIGHT = {
    "meta_2026": 1.0,
    "google_2026": 1.0,
    "shopify_2026": 1.0,
    "aeo_2026": 1.0,
    "email_2026": 1.0,
    "meta_2025_andromeda": 0.95,
    "evergreen": 0.95,
    "meta_2024": 0.75,
    "meta_pre_2024": 0.5,
}
AUTHORITY_WEIGHT = {1: 1.5, 2: 1.15, 3: 0.9}
# a brand's market also accepts cards written for these markets
MARKET_COMPAT = {
    "india_cod_heavy": {"any", "india_cod_heavy"},
    "india_prepaid": {"any", "india_prepaid", "global_prepaid"},
    "global_prepaid": {"any", "global_prepaid"},
}
STOP = set("a an the and or of to in on for with is are be by at as it this that from your you we our if then than".split())


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9%₹$]+", text.lower()) if t not in STOP and len(t) > 1]


def _resolve_domain_paths(domains: list[str] | tuple[str, ...] | set[str] | str | None) -> list[Path]:
    if domains is None:
        return sorted(LIBRARY.glob("*.jsonl"))
    if isinstance(domains, str):
        domain_list = list(DOMAIN_DIRS.keys()) if domains == "all" else [domains]
    else:
        domain_list = list(domains)
    unknown = [d for d in domain_list if d not in DOMAIN_DIRS]
    if unknown:
        raise ValueError(f"Unknown playbook domain(s): {', '.join(unknown)}")
    paths: list[Path] = []
    seen: set[Path] = set()
    for d in domain_list:
        folder = DOMAIN_DIRS[d]
        if not folder.exists():
            continue
        for p in sorted(folder.glob("*.jsonl")):
            if p not in seen:
                seen.add(p)
                paths.append(p)
    return paths


# Parsed card files, kept while each file is unchanged: path -> ((change time, size), cards).
_FILES: dict = {}
_FILES_LOCK = threading.Lock()


def _file_cards(p: Path) -> list[dict]:
    st = p.stat()
    sig = (st.st_mtime_ns, st.st_size)
    with _FILES_LOCK:
        hit = _FILES.get(str(p))
    if hit and hit[0] == sig:
        return hit[1]
    cards = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            c["_file"] = p.name
            cards.append(c)
    with _FILES_LOCK:
        _FILES[str(p)] = (sig, cards)
    return cards


def load_cards(
    paths: list[Path] | None = None,
    domains: list[str] | tuple[str, ...] | set[str] | str | None = None,
) -> list[dict]:
    """The cards in these files. Each card is a fresh top-level dict (the parsed files are reused while unchanged);
    treat nested values as read-only."""
    resolved = _resolve_domain_paths(domains) if paths is None else paths
    return [dict(c) for p in resolved for c in _file_cards(Path(p))]


def load_cards_for(
    root: str | Path | None,
    domains: list[str] | tuple[str, ...] | set[str] | str | None = None,
) -> list[dict]:
    """The shared library plus this brand's own expert cards (clients/<brand>/knowledge/expert_cards.jsonl)."""
    extra = Path(root) / "knowledge" / "expert_cards.jsonl" if root else None
    return load_cards(domains=domains) + (load_cards([extra]) if extra is not None and extra.exists() else [])


def brand_filter(brain: dict) -> dict:
    ident = brain.get("identity", {})
    return {
        "spend_tier": ident.get("spend_tier", "any"),
        "conversion_volume": ident.get("conversion_volume", "any"),
        "aov_tier": ident.get("aov_tier", "any"),
        "market": ident.get("market", "any"),
        "cash": ident.get("cash_position") or "any",
        "team": ident.get("team_capacity") or "any",
    }


def passes(card: dict, f: dict) -> tuple[bool, str]:
    aw = card.get("applies_when", {})
    for dim in ("spend_tier", "conversion_volume", "aov_tier"):
        allowed = set(aw.get(dim, ["any"]))
        if "any" not in allowed and f[dim] != "any" and f[dim] not in allowed:
            return False, f"{dim} {f[dim]} not in {sorted(allowed)}"
    allowed = set(aw.get("market", ["any"]))
    if f["market"] != "any" and not (allowed & MARKET_COMPAT.get(f["market"], {"any", f["market"]})):
        return False, f"market {f['market']} not in {sorted(allowed)}"
    pre = card.get("preconditions") or {}
    for dim in ("cash", "team"):                      # FIN and OPS: what the brand can actually fund and staff
        allowed = set(pre.get(dim, ["any"]))
        if "any" not in allowed and f.get(dim, "any") != "any" and f[dim] not in allowed:
            return False, f"{dim} {f[dim]} not in {sorted(allowed)}"
    return True, "fits brand scale"


def outcome_weight(rec: dict | None) -> float:
    """0.5 to 1.5 from a card's record: (right + 1) / (right + wrong + 2) + 0.5, so no record = 1.0."""
    if not rec:
        return 1.0
    return (rec.get("right", 0) + 1) / (rec.get("right", 0) + rec.get("wrong", 0) + 2) + 0.5


class Retriever:
    """Hybrid search: BM25 (words) and embeddings (meaning), each cut at its own knee.

    A card both methods rank above their knees is a strong match and comes back in full. A card only one method
    ranks highly is a possible match and comes back as its claim, for the model to open if it looks relevant.
    Near-duplicates (embeddings almost identical, e.g. the same rule from two sources) are merged into the
    higher-ranked card. Without an embedder (no key, offline, tests) it is BM25 alone with the knee cut.
    """

    DUPLICATE = 0.95  # cosine above which two cards say the same thing

    def __init__(self, cards: list[dict], brain: dict | None = None, outcomes: dict | None = None, embedder=None):
        self.outcomes = outcomes or {}  # card id -> {"right": n, "wrong": n, ...}
        from datetime import date as _date
        self.today = _date.today()
        self.filter = brand_filter(brain or {})
        self.all = cards
        self.rejected = []
        self.cards = []
        for c in cards:
            ok, why = passes(c, self.filter)
            (self.cards if ok else self.rejected).append(c if ok else (c["id"], why))
        self.docs = [tokens(" ".join([c["title"], c["claim"], c["claim"], c["body"], c.get("topic", "")])) for c in self.cards]
        self.tfs = [Counter(d) for d in self.docs]       # term counts per card, built once (not per query)
        self.df = Counter(t for tf in self.tfs for t in tf)
        self.avgdl = sum(map(len, self.docs)) / max(1, len(self.docs))
        self.embedder = embedder
        self.vecs = embedder.embed([card_text(c) for c in self.cards]) if embedder is not None and self.cards else None
        self.by_id = {c["id"]: c for c in self.cards}

    def _bm25(self, q: list[str], i: int, k1: float = 1.4, b: float = 0.75) -> float:
        d, tf, n = self.docs[i], self.tfs[i], len(self.docs)
        s = 0.0
        for t in q:
            if t not in tf:
                continue
            idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
            s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(d) / self.avgdl))
        return s

    def _weight(self, c: dict, skill: str | None) -> float:
        w = ERA_WEIGHT.get(c.get("platform_era"), 0.8) * AUTHORITY_WEIGHT.get(c.get("authority_tier"), 1.0)
        if skill and (c.get("skill") == skill or skill in c.get("also_skills", [])):
            w *= 1.25
        if c.get("needs_review"):          # the platform page behind it changed: still shown, ranked lower until re-read
            w *= 0.6
        pub = re.match(r"(\d{4})-(\d{2})", c.get("published") or "")
        if pub and c.get("platform_era", "evergreen") != "evergreen" and not c.get("checked"):
            months = (self.today.year - int(pub.group(1))) * 12 + self.today.month - int(pub.group(2))
            if months > 18:                  # Meta mechanics age fast (source-library contract: MCR retires after 18 months)
                w *= 0.7
        return w * outcome_weight(self.outcomes.get(c["id"]))

    def search(self, query: str, skill: str | None = None, topic: str | None = None, k: int | None = None,
               include_possible: bool = False) -> list[dict]:
        """Cards for `query`, best first. By default the scores decide how many (strong matches only;
        include_possible=True adds the possible ones). k forces a fixed count, for callers that want one."""
        idx = [i for i, c in enumerate(self.cards) if not topic or c.get("topic") == topic]
        q = tokens(query)
        bm = {i: self._bm25(q, i) for i in idx}
        lex_pos = sorted((i for i in idx if bm[i] > 0), key=lambda i: -bm[i])
        lex_rank = {i: r for r, i in enumerate(lex_pos)}
        lex_keep = set(lex_pos[:knee([bm[i] for i in lex_pos])])
        sem, sem_rank, sem_keep = {}, {}, set()
        qv = self.embedder.embed([query], task="RETRIEVAL_QUERY") if self.vecs is not None and idx else None
        if qv is not None:
            sims = self.vecs[idx] @ qv[0]
            sem = dict(zip(idx, sims.tolist()))
            order = sorted(idx, key=lambda i: -sem[i])
            sem_rank = {i: r for r, i in enumerate(order)}
            sem_keep = set(order[:knee([sem[i] for i in order])])
        if sem:
            strong = lex_keep & sem_keep
            possible = (lex_keep | sem_keep) - strong
            pool = set(lex_pos) | set(sem)
        else:
            strong, possible, pool = lex_keep, set(), set(lex_pos)

        def fused(i: int) -> float:  # reciprocal rank fusion; 60 is the method's standard smoothing constant
            f = sum(1 / (60 + r[i] + 1) for r in (lex_rank, sem_rank) if i in r)
            return f * self._weight(self.cards[i], skill)

        ranked = sorted(pool, key=lambda i: -fused(i))
        chosen = ranked if k is not None else [i for i in ranked if i in strong or (include_possible and i in possible)]
        out, kept = [], []
        for i in chosen:
            dup = None
            if self.vecs is not None:
                dup = next((n for n, j in enumerate(kept) if float(self.vecs[i] @ self.vecs[j]) > self.DUPLICATE), None)
            if dup is not None:
                out[dup].setdefault("same_as", []).append(self.cards[i]["id"])
                continue
            c = self.cards[i]
            out.append({"score": round(fused(i), 5), "match": "strong" if i in strong else "possible",
                        "bm25": round(bm.get(i, 0.0), 3), "meaning": round(sem[i], 3) if i in sem else None,
                        "id": c["id"], "title": c["title"], "claim": c["claim"], "skill": c["skill"],
                        "topic": c["topic"], "authority_tier": c["authority_tier"], "platform_era": c["platform_era"],
                        "applies_when": c["applies_when"], "source": c["source"], "body": c["body"],
                        "track_record": self.outcomes.get(c["id"])})
            kept.append(i)
            if k is not None and len(out) >= k:
                break
        return out

    def get(self, ids: list[str]) -> list[dict]:
        return [self.by_id[i] for i in ids if i in self.by_id]

    def stats(self) -> dict:
        return {"library": len(self.all), "fit_brand": len(self.cards), "filtered_out": len(self.rejected),
                "brand_filter": self.filter, "search": "hybrid (BM25 + embeddings)" if self.vecs is not None else "BM25"}


def card_text(c: dict) -> str:
    return f"{c['title']}. {c['claim']} {c['body']}"


def default_embedder():
    """The cached Gemini embedder for the card library, or None when there is no key."""
    from core.knowledge.embed import Embedder, api_key

    key = api_key()
    if not key:              # no key: skip reading the cache file at all
        return None
    return Embedder(cache=LIBRARY / ".embeddings.json", key=key)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--brand")
    ap.add_argument("--skill")
    ap.add_argument("--topic")
    ap.add_argument("-k", type=int, default=None, help="fixed count; by default the scores decide")
    a = ap.parse_args(argv)
    brain = json.loads((Path(a.brand) / "brand_brain.json").read_text(encoding="utf-8")) if a.brand else {}
    r = Retriever(load_cards(), brain, embedder=default_embedder())
    print(json.dumps(r.stats()))
    for hit in r.search(a.query, a.skill, a.topic, a.k, include_possible=True):
        print(f"\n[{hit['id']}] {hit['match']} {hit['score']}  {hit['title']}\n  {hit['claim']}\n  {hit['source'].get('url') or hit['source'].get('title')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
