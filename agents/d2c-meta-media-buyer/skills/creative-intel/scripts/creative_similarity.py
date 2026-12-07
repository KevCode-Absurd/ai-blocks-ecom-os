"""Build the creative lookalike index: every library ad with what it shows, says and earned.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_similarity.py clients/brand-01

Writes outputs/creative-intel/similarity/index.json, one row per ad in ads_scored.csv:
- labels: the Gemini labels (hook type, talent, product, offer, proof, occasion, angle, production, pacing...),
  the script archetype, hook promise, opening and length band, and the copy features;
- beats: the video's beat sequence (hook > product reveal > offer > CTA...);
- text: what it shows and says (Gemini summary, hook note, on-screen text, transcript, primary text, headline),
  embedded with Gemini for meaning (cached in creative_library/embeddings.json; no key = words only);
- results: spend, ROAS, like-for-like index (value / value expected at the same month's and role's ROAS) with
  its value and expected value, hook and hold rate, conversion rate, estimated gross profit.
core/knowledge/creative_search.py answers "ads like this one" and "ads like this concept" from it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[4]))
from core.engine.workspace import Workspace
from core.knowledge.creative_search import index_texts
from core.knowledge.embed import Embedder
from creative_deep import ad_index, ad_month_rows, script_features
from creative_regression import role

TEXT_TAGS = {"tag_hook_note", "tag_hook_text_on_screen", "tag_offer_note", "tag_summary", "tag_transcript"}
SCORE_TAGS = {"tag_cuts_per_10s", "tag_thumb_stop_score", "tag_product_clarity_score", "tag_brand_fit_score"}


def num(v):
    try:
        f = float(v)
        return None if np.isnan(f) else f
    except (TypeError, ValueError):
        return None


def run(path: str) -> dict:
    ws = Workspace(path)
    a = ws.csv("outputs/creative-intel/ads_scored.csv")
    if a is None:
        raise SystemExit("run creative_regression.py first (needs outputs/creative-intel/ads_scored.csv)")
    a["ad_id"] = a.ad_id.astype(str)
    cre, ads_meta = ws.csv("meta/creatives.csv"), ws.csv("meta/ads.csv")
    fmt = dict(zip(cre.ad_id.astype(str), cre.format)) if cre is not None else {}
    cname = dict(zip(ads_meta.ad_id.astype(str), ads_meta.campaign_name)) if ads_meta is not None and "campaign_name" in ads_meta else {}
    roles = {ad: role(str(cname.get(ad, "")), str(fmt.get(ad, ""))) for ad in set(fmt) | set(cname)}
    roles.update(dict(zip(a.ad_id, a.role)))
    m = ad_month_rows(ws, roles)
    idx = ad_index(m).set_index("ad_id") if m is not None else pd.DataFrame()
    sf, _ = script_features(ws, a)
    sfd = {r["ad_id"]: r for r in sf.to_dict("records")} if len(sf) else {}
    man = ws.csv("creative_library/manifest.csv")
    media = {}
    if man is not None:
        for r in man.to_dict("records"):
            files = [f for col in ("local_files", "poster_files", "dpa_preview_files") if isinstance(r.get(col), str)
                     for f in r[col].split("|") if f]
            media[str(r["ad_id"])] = files

    rows = []
    for r in a.to_dict("records"):
        ad = r["ad_id"]
        labels = {}
        for k, v in r.items():
            if k.startswith("tag_") and k not in TEXT_TAGS | SCORE_TAGS and isinstance(v, (str, bool)) and str(v) not in ("", "nan"):
                labels[k[4:]] = str(v)
            elif k.startswith("copy_") and str(v).lower() == "true":
                labels[k] = "yes"
        for k in ("format", "role"):
            if isinstance(r.get(k), str):
                labels[k] = r[k]
        s = sfd.get(ad, {})
        for k in ("s_archetype", "s_hook_promise", "s_opening", "s_product_by", "s_ending", "s_pacing"):
            if isinstance(s.get(k), str) and s[k]:
                labels[k[2:]] = s[k]
        L = num(r.get("video_length_s"))
        if L:
            labels["length_band"] = ("under 10s" if L < 10 else "10-15s" if L < 15 else "15-20s" if L < 20 else
                                     "20-30s" if L < 30 else "30-45s" if L < 45 else "45s+")
        beats = [b["beat"] for b in s.get("_beats", [])] if s else []
        text = {"summary": r.get("tag_summary"), "hook": r.get("tag_hook_note"), "on_screen": r.get("tag_hook_text_on_screen"),
                "transcript": r.get("tag_transcript"), "first_line": s.get("s_first_line"),
                "primary_text": r.get("primary_text"), "headline": r.get("headline")}
        text = {k: str(v) for k, v in text.items() if isinstance(v, str) and v.strip() and v != "nan"}
        ix = idx.loc[ad] if ad in idx.index else None
        rows.append({
            "ad_id": ad, "ad_name": r.get("ad_name"), "campaign_name": r.get("campaign_name"), "format": r.get("format"),
            "role": r.get("role"), "first_month": r.get("first_month"), "last_month": r.get("last_month"),
            "media": media.get(ad, []), "labels": labels, "beats": beats, "text": text,
            "results": {"spend": num(r.get("spend")), "roas": num(r.get("roas")), "purchases": num(r.get("purchases")),
                        "index": num(ix["ad_index"]) if ix is not None else None,
                        "value": num(ix["value"]) if ix is not None else None,
                        "expected": num(ix["expected"]) if ix is not None else None,
                        "hook_rate": num(r.get("hook_rate")), "hold_rate": num(r.get("hold_rate")), "cvr": num(r.get("cvr")),
                        "est_gp": num(r.get("est_gp")), "video_length_s": L},
        })
    emb = Embedder(cache=ws.root / "creative_library/embeddings.json")
    vecs = emb.embed(index_texts(rows), task="SEMANTIC_SIMILARITY") if rows else None
    out = ws.outputs / "creative-intel/similarity"
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.json").write_text(json.dumps({"ads": rows, "meaning": vecs is not None}, ensure_ascii=False, default=str),
                                    encoding="utf-8")
    return {"ads_indexed": len(rows), "with_index": sum(1 for x in rows if x["results"]["index"] is not None),
            "with_script_beats": sum(1 for x in rows if x["beats"]), "meaning_search": vecs is not None,
            "index": str((out / "index.json").relative_to(ws.root))}


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), default=str))
