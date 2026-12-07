"""Ads like this winner: search a brand's creative library by what an ad shows, says and means.

    from core.knowledge.creative_search import CreativeIndex
    ix = CreativeIndex.load("clients/brand-01")
    ix.similar(ad_id="120212345678")                         # past ads most like this one
    ix.similar(text="model wearing a chain, question hook")  # past ads most like a new concept

Similarity is the mean of whichever of these both sides have:
- labels: share of label values they have in common (Gemini labels, script archetype and opening, copy features);
- beats: how alike the two videos' beat sequences are (difflib ratio);
- meaning: cosine of their Gemini text embeddings (summary, hook, on-screen text, transcript, copy).
A described concept is matched on meaning (and on words when there is no embedding key).
How many lookalikes come back is set by the knee of the similarity scores, not a fixed count. The group line
says how the lookalikes did together: value earned over value expected at the same month's and role's ROAS.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path


from core.engine.select import knee
from core.knowledge.embed import Embedder

INDEX = "outputs/creative-intel/similarity/index.json"


def index_texts(rows: list[dict]) -> list[str]:
    return [" | ".join(f"{k}: {v}" for k, v in r["text"].items()) or (r.get("ad_name") or "") for r in rows]


def _tokens(s: str) -> list[str]:
    return re.findall(r"[a-z0-9₹%]+", s.lower())


class CreativeIndex:
    def __init__(self, rows: list[dict], embedder: Embedder | None = None):
        self.rows = rows
        self.by_id = {r["ad_id"]: n for n, r in enumerate(rows)}
        self.embedder = embedder
        self.vecs = embedder.embed(index_texts(rows), task="SEMANTIC_SIMILARITY") if embedder and rows else None
        self.docs = [Counter(_tokens(t)) for t in index_texts(rows)]
        self.df = Counter(t for d in self.docs for t in d)

    @classmethod
    def load(cls, root: str | Path) -> "CreativeIndex":
        root = Path(root)
        p = root / INDEX
        if not p.exists():
            raise FileNotFoundError(f"{INDEX} is missing: run creative_similarity.py (creative-intel step)")
        rows = json.loads(p.read_text(encoding="utf-8"))["ads"]
        emb = Embedder(cache=root / "creative_library/embeddings.json")
        return cls(rows, emb if emb.key or emb.cache else None)

    def _tfidf(self, a: Counter, b: Counter) -> float:
        n = len(self.docs)
        w = lambda d: {t: c * math.log(1 + n / (1 + self.df[t])) for t, c in d.items()}
        wa, wb = w(a), w(b)
        dot = sum(v * wb.get(t, 0) for t, v in wa.items())
        na, nb = math.sqrt(sum(v * v for v in wa.values())), math.sqrt(sum(v * v for v in wb.values()))
        return dot / (na * nb) if na and nb else 0.0

    def _pair(self, i: int, j: int) -> dict:
        a, b = self.rows[i], self.rows[j]
        parts = {}
        la, lb = set(a["labels"].items()), set(b["labels"].items())
        if la and lb:
            parts["labels"] = len(la & lb) / len(la | lb)
        if a["beats"] and b["beats"]:
            parts["beats"] = SequenceMatcher(None, a["beats"], b["beats"]).ratio()
        if self.vecs is not None:
            parts["meaning"] = float(self.vecs[i] @ self.vecs[j])
        else:
            parts["words"] = self._tfidf(self.docs[i], self.docs[j])
        return parts

    def similar(self, ad_id: str | None = None, text: str | None = None) -> dict:
        if ad_id is None and not text:
            return {"error": "give an ad_id or a description"}
        scored = []
        if ad_id is not None:
            ad_id = re.sub(r"\D", "", str(ad_id))
            if ad_id not in self.by_id:
                return {"error": f"ad {ad_id} is not in the creative library (ads with enough spend only)"}
            i = self.by_id[ad_id]
            for j in range(len(self.rows)):
                if j != i:
                    p = self._pair(i, j)
                    scored.append((sum(p.values()) / len(p), j, p))
            target = self._card(i)
        else:
            qv = self.embedder.embed([text], task="SEMANTIC_SIMILARITY") if self.vecs is not None else None
            qt = Counter(_tokens(text))
            words = set(_tokens(text))
            for j, r in enumerate(self.rows):
                p = {"meaning": float(self.vecs[j] @ qv[0])} if qv is not None else {"words": self._tfidf(qt, self.docs[j])}
                hits = [v for v in r["labels"].values() if set(_tokens(v.replace("_", " "))) & words]
                if r["labels"]:
                    p["labels_named"] = len(hits) / len(r["labels"])
                scored.append((sum(p.values()) / len(p), j, p))
            target = {"description": text}
        scored.sort(key=lambda x: -x[0])
        keep = scored[:knee([s for s, _, _ in scored])]
        tmedia = set(self.rows[self.by_id[ad_id]]["media"]) if ad_id is not None else set()
        looks = [{**self._card(j), "similarity": round(s, 3), "parts": {k: round(v, 3) for k, v in p.items()},
                  "same_media": bool(tmedia & set(self.rows[j]["media"])),  # same image or video, run as another ad
                  "shared_labels": sorted(f"{k}={v}" for k, v in self.rows[j]["labels"].items()
                                          if ad_id is not None and self.rows[self.by_id[ad_id]]["labels"].get(k) == v)}
                 for s, j, p in keep]
        same = [x for x in looks if x["same_media"]]
        return {"target": target, "lookalikes": looks, "group": self._group([j for _, j, _ in keep]),
                "same_media_spread": {"ads": len(same), "index_range": [min(x["results"]["index"] or 0 for x in same),
                                                                       max(x["results"]["index"] or 0 for x in same)]}
                if same else None,
                "how": "similarity = mean of label overlap, beat-sequence match and meaning (embeddings); "
                       "how many come back is set by where the similarity scores fall away"}

    def _card(self, j: int) -> dict:
        r = self.rows[j]
        return {"ad_id": r["ad_id"], "ad_name": r["ad_name"], "campaign": r["campaign_name"], "format": r["format"],
                "role": r["role"], "months": f"{r['first_month']} to {r['last_month']}", "media": r["media"],
                "results": r["results"], "labels": r["labels"], "beats": " > ".join(r["beats"]),
                "summary": r["text"].get("summary")}

    def _group(self, js: list[int]) -> dict:
        res = [self.rows[j]["results"] for j in js]
        val = sum(r["value"] or 0 for r in res if r["expected"])
        exp = sum(r["expected"] or 0 for r in res if r["expected"])
        spend = sum(r["spend"] or 0 for r in res)
        winners = [self.rows[j] for j in js if (self.rows[j]["results"]["index"] or 0) > 1]
        losers = [self.rows[j] for j in js if self.rows[j]["results"]["index"] is not None and self.rows[j]["results"]["index"] <= 1]

        def common(rows):
            c = Counter(f"{k}={v}" for r in rows for k, v in r["labels"].items())
            return {k: n / len(rows) for k, n in c.items()} if rows else {}

        cw, cl = common(winners), common(losers)
        diff = sorted(((k, cw.get(k, 0) - cl.get(k, 0)) for k in set(cw) | set(cl)), key=lambda x: -abs(x[1]))
        return {"ads": len(js), "spend": round(spend), "index": round(val / exp, 3) if exp else None,
                "beat_expectation": len(winners), "below_expectation": len(losers),
                "labels_winners_have_more": [{"label": k, "share_gap": round(d, 2)} for k, d in diff if d > 0] if winners and losers else [],
                "labels_losers_have_more": [{"label": k, "share_gap": round(-d, 2)} for k, d in diff if d < 0] if winners and losers else [],
                "note": "index = value the lookalikes earned / value expected at the same month's and role's ROAS"}
