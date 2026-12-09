"""New creatives and creative concepts for the Oracle (PRD 19, section 6 layers L6 and L8, section 9 tabs 2 and 3).

    fs = creative_features(panel)                       # outcome-free features per ad, and a similarity between ads
    rep = cold_start_backtest(panel, params)            # can we tell a good new ad from a weak one before launch?
    out = forecast_creative(root, ad_like={...}, ...)   # a range for a new creative, in an old or a new campaign
    cs = concepts(root)                                  # prospecting concepts ranked by predicted ROAS
    res = generate(root, concept_id, "script")           # a script, a sample image or a draft AI UGC video job

What is predicted. A new ad's effect relative to its campaign over its first 14 days:

    r = log((ad revenue + m) / (ad spend x campaign ROAS over the same days + m))

m is one average order's value, so an ad with little spend sits near 0 ("like an average ad"). r composes with the
campaign forecast: ad ROAS = campaign ROAS x exp(r). A new campaign uses the funnel pool's forecast times the
"new campaign" multiplier measured from the brand's own launches.

The kNN prior (L6): r_hat = sum w_j r_j / (sum w_j + kappa) over the K most similar past ads of the same funnel pool,
with w_j = exp((sim - 1) / T) x 0.5 ^ (age_j / h) x n_j / (n_j + 5), n_j = the neighbour's orders' worth of
evidence. Writing exp((sim - 1) / T) instead of exp(sim / T) only rescales the weights so that kappa reads as
"this many perfect matches". K, T, kappa and h are tuned on the validation weeks only; the holdout is read once.

As-of rule. At origin t a neighbour counts only if it launched before t, and its result is read from its first days
up to t only (a neighbour launched 5 days before t shows 5 days, not 14). Features describe the creative, never a
result, so they are safe at any origin (PRD 19, section 4).
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.oracle import backtest as B
from core.oracle import model as M
from core.oracle import store
from core.oracle.model import Params
from core.oracle.panel import POOL_LABEL, Panel, open_warehouse
from core.oracle.panel import load_cached as load   # one panel per brand and warehouse version, shared

WINDOW = 14              # first days of an ad that we predict
SOLO_SHARE = 0.95        # an ad with 95%+ of its campaign's spend says nothing about itself vs its siblings
NEW_CAMP_DAYS = 3        # "new campaign": the ad launched within 3 days of the campaign's first spend
OLD_CAMP_DAYS = 14       # "existing campaign": the campaign had spent for more than 14 days already
N_PRIOR = 5.0            # evidence weight n / (n + 5)
HASH_DIM = 1024
BLOCK_WEIGHT = {"shape": 1.0, "tags": 2.0, "words": 1.0, "audience": 0.5, "embed": 2.0}
TEXT_TAGS = ("el_hook_text_on_screen",)
SCORE_TAGS = ("el_brand_fit_score", "el_product_clarity_score", "el_thumb_stop_score", "el_cuts_per_10s")
GRID_K = (3, 5, 10, 20, 40)
GRID_T = (0.03, 0.05, 0.1, 0.2, 0.5)
GRID_KAPPA = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0)
GRID_HALF = (90.0, 180.0, 365.0, 3650.0)
DEFAULT_KNN = {"K": 10, "T": 0.1, "kappa": 2.0, "recency_half_life": 365.0}
DEFAULT_RESID = {"levels": [0.1, 0.5, 0.9], "q": [-0.8, 0.0, 0.8]}
DEFAULT_B = 0.6
DRAWS = 4000
INDEX_FILE = "outputs/creative-intel/similarity/index.json"
EMBED_FILE = "creative_library/embeddings.json"
CONCEPT_FORMATS = ("video", "single_image", "carousel")
ELEMENTS: tuple[tuple[str, str, str], ...] = (
    # (key, column, plain label)
    ("hook", "el_hook_type", "Hook"),
    ("angle", "el_angle", "Angle"),
    ("format", "format", "Format"),
    ("talent", "el_talent", "Talent"),
    ("setting", "el_v2_setting", "Setting"),
    ("shoot_style", "el_v2_shoot_style", "Shoot style"),
    ("shot", "el_v2_shot_type", "Shot"),
    ("offer", "el_offer_type", "Offer"),
    ("proof", "el_proof_type", "Proof"),
    ("tone", "el_tone", "Tone"),
    ("length", "el_length_bucket", "Length"),
    ("product", "el_product_category", "Product"),
)
CONCEPT_CORE = ("hook", "angle", "format", "talent", "setting")
VIDEO_KEYS = ("SEEDANCE_API_KEY", "HIGGSFIELD_API_KEY", "VEO_API_KEY", "KLING_API_KEY")
IMAGE_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY")
_STOP = frozenset("the a an and or of to in on for with by at from is are be this that it its your you our we us "
                  "my me i as so if all any now new get shop www com http https".split())


# ================================================================== 1. features

def _tokens(text: str) -> list[str]:
    text = re.sub(r"https?://\S+|www\.\S+", " ", str(text or "").lower())
    return [w for w in re.findall(r"[a-z0-9₹%]+", text) if len(w) >= 2 and w not in _STOP]


def _band(lengths: Any, fmt: str) -> str:
    vals = []
    for x in re.split(r"[,|; ]+", str(lengths or "")):
        try:
            vals.append(float(x))
        except ValueError:
            continue
    if not vals:
        return "video_unknown" if "video" in str(fmt or "") else "static"
    v = max(vals)
    return "under_10s" if v < 10 else "10_20s" if v < 20 else "20_40s" if v < 40 else "over_40s"


def _score_band(v: float) -> str:
    return "low" if v < 4 else "mid" if v < 7 else "high"


def _clean_val(v: Any) -> str | None:
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return s if s and s.lower() not in ("nan", "none", "<na>") else None


def _norm_audience(v: Any) -> str:
    s = (_clean_val(v) or "unknown").lower()
    return re.sub(r"\s*\(suggested\)", "", s).strip()


def raw_creative(row: dict[str, Any]) -> dict[str, Any]:
    """One ad (a meta_creatives + ad_elements + adset_audiences row, or a dict from the screen) in plain parts."""
    fmt = (_clean_val(row.get("format")) or "unknown").lower()
    tags: dict[str, str] = {}
    for k, v in row.items():
        if not str(k).startswith("el_") or k in TEXT_TAGS:
            continue
        if k in SCORE_TAGS:
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv == fv:
                tags[k] = _score_band(fv)
            continue
        cv = _clean_val(v)
        if cv is not None:
            tags[k] = cv.lower()
    text = " ".join(x for x in (_clean_val(row.get("primary_text")), _clean_val(row.get("headline")),
                                _clean_val(row.get("el_hook_text_on_screen")), _clean_val(row.get("description")))
                    if x)
    return {"format": fmt, "band": _band(row.get("video_lengths_s") or row.get("video_length_s"), fmt), "tags": tags,
            "text": text, "audience": {"audience_type": _norm_audience(row.get("audience_type")),
                                       "age_range": (_clean_val(row.get("age_range")) or "unknown").lower(),
                                       "gender_target": (_clean_val(row.get("gender_target")) or "unknown").lower()}}


def _unit(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=-1, keepdims=True)
    return m / np.where(n == 0, 1.0, n)


@dataclass
class FeatureSet:
    """Outcome-free features for every ad in panel.grids["ad"] (row i = ids[i]), in blocks:
    shape (format + video length band), tags (Gemini el_* labels), words (hashed bag of words of the copy and the
    on-screen hook), audience (audience type, age range, gender) and embed (Gemini text embedding, where mapped).
    Similarity between two ads = weighted mean of the block cosines both ads have."""
    ids: list[str]
    blocks: dict[str, np.ndarray]
    has: dict[str, np.ndarray]
    vocab: dict[str, dict[str, int]]
    idf: np.ndarray
    raw: list[dict[str, Any]]
    embed_note: str = "no embeddings found"
    thumbs: dict[str, str] = field(default_factory=dict)
    _sim: np.ndarray | None = None

    @property
    def n(self) -> int:
        return len(self.ids)

    def sim_matrix(self) -> np.ndarray:
        if self._sim is None:
            num = np.zeros((self.n, self.n))
            den = np.zeros((self.n, self.n))
            for b, a in BLOCK_WEIGHT.items():
                if b not in self.blocks:
                    continue
                h = self.has[b].astype(float)
                num += a * (self.blocks[b] @ self.blocks[b].T)
                den += a * np.outer(h, h)
            self._sim = np.where(den > 0, num / np.maximum(den, 1e-12), 0.0)
        return self._sim

    def encode(self, raw: dict[str, Any], embed: np.ndarray | None = None) -> dict[str, np.ndarray | None]:
        """The same blocks for a creative that is not in the panel (an upload or a described idea)."""
        out: dict[str, np.ndarray | None] = {}
        for b, keys in (("shape", [f"format={raw['format']}", f"band={raw['band']}"]),
                        ("tags", [f"{k}={v}" for k, v in raw["tags"].items()]),
                        ("audience", [f"{k}={v}" for k, v in raw["audience"].items()])):
            voc = self.vocab.get(b) or {}
            v = np.zeros(len(voc))
            for k in keys:
                if k in voc:
                    v[voc[k]] = 1.0
            out[b] = _unit(v) if v.any() else None
        toks = _tokens(raw["text"])
        if toks:
            v = np.zeros(HASH_DIM)
            for t in toks:
                v[zlib.crc32(t.encode()) % HASH_DIM] += 1.0
            v = np.log1p(v) * self.idf
            out["words"] = _unit(v) if v.any() else None
        else:
            out["words"] = None
        out["embed"] = _unit(np.asarray(embed, dtype=float)) if embed is not None and "embed" in self.blocks else None
        return out

    def sim_to(self, q: dict[str, np.ndarray | None]) -> np.ndarray:
        num = np.zeros(self.n)
        den = np.zeros(self.n)
        for b, a in BLOCK_WEIGHT.items():
            v = q.get(b)
            if v is None or b not in self.blocks or self.blocks[b].shape[1] != len(v):
                continue
            h = self.has[b].astype(float)
            num += a * (self.blocks[b] @ v)
            den += a * h
        return np.where(den > 0, num / np.maximum(den, 1e-12), 0.0)

    def row(self, i: int) -> dict[str, np.ndarray | None]:
        return {b: (self.blocks[b][i] if self.has[b][i] else None) for b in self.blocks}

    def describe(self) -> dict[str, Any]:
        return {"ads": self.n, "blocks": {b: {"dims": int(self.blocks[b].shape[1]), "ads_with_it": int(self.has[b].sum()),
                                              "weight": BLOCK_WEIGHT[b]} for b in self.blocks},
                "embedding_mapping": self.embed_note,
                "how": "Similarity is the weighted mean of the cosines of the parts both ads have: format and length, "
                       "Gemini labels, words in the copy, audience, and the Gemini text embedding. No part uses results."}


def _library_embeddings(library: Path | None, ids: list[str]) -> tuple[dict[str, np.ndarray], dict[str, str], str]:
    """ad id -> Gemini embedding, and ad id -> thumbnail path.

    The mapping: embeddings.json is the Embedder cache (core/knowledge/embed.py), keyed by
    sha256("gemini-embedding-001|768|SEMANTIC_SIMILARITY|<text>"). The text is the creative index's own text for that
    ad (core/knowledge/creative_search.index_texts on outputs/creative-intel/similarity/index.json), so we rebuild the
    exact key per ad and keep only exact hits. Nothing is matched by name or by guess."""
    emb: dict[str, np.ndarray] = {}
    thumbs: dict[str, str] = {}
    if library is None:
        return emb, thumbs, "no creative library given"
    library = Path(library)
    note = "no creative index or embeddings file in the creative library"
    ix, ef = library / INDEX_FILE, library / EMBED_FILE
    want = set(ids)
    if ix.is_file() and ef.is_file():
        try:
            from core.knowledge.creative_search import index_texts
            from core.knowledge.embed import Embedder
            rows = json.loads(ix.read_text(encoding="utf-8")).get("ads") or []
            cache = json.loads(ef.read_text(encoding="utf-8"))
            keys = [Embedder._k(t, "SEMANTIC_SIMILARITY") for t in index_texts(rows)]
            for r, k in zip(rows, keys):
                aid = str(r.get("ad_id") or "")
                if aid in want and k in cache:
                    emb[aid] = np.asarray(cache[k], dtype=float)
            note = (f"{len(emb)} ads matched exactly: the embeddings file is keyed by a hash of the creative index's "
                    f"text for each ad, so each key is rebuilt from that ad's index text ({len(rows)} ads in the index)")
        except (OSError, ValueError, TypeError, ImportError) as e:
            note = f"could not read the creative index or embeddings ({type(e).__name__})"
    for name in ("manifest.csv", "media/ad_media.csv"):
        f = library / "creative_library" / name
        if not f.is_file():
            continue
        try:
            with f.open(encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    aid = str(r.get("ad_id") or "")
                    if aid not in want or aid in thumbs:
                        continue
                    files = [x for c in ("poster_files", "local_files", "dpa_preview_files")
                             for x in str(r.get(c) or "").split("|") if x]
                    pic = next((x for x in files if x.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))), None)
                    if pic:
                        thumbs[aid] = f"creative_library/{pic}"
        except (OSError, csv.Error):
            continue
    return emb, thumbs, note


# Keyed on the panel's brand and warehouse version when it came from load_cached (so a new panel for the same data
# hits), else on the panel object itself. Kept small: an entry holds its panel.
_FS_CACHE: dict[tuple, tuple[Panel, FeatureSet]] = {}
_FS_MAX = 3


def _library_sig(library: Path | str | None) -> tuple:
    """The library files creative_features reads, so a new embeddings file or thumbnail list is picked up."""
    if not library:
        return ()
    out = []
    for rel in (INDEX_FILE, EMBED_FILE, "creative_library/manifest.csv", "creative_library/media/ad_media.csv"):
        try:
            st = (Path(library) / rel).stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def creative_features(panel: Panel, library: Path | str | None = None) -> FeatureSet:
    """Outcome-free features for every ad of the panel. `library` is the brand folder that holds creative_library/
    and outputs/creative-intel/ (embeddings and thumbnails); without it the embedding block is left out."""
    g = panel.grids.get("ad")
    ids = list(g.ids) if g is not None else []
    ver = getattr(panel, "version", None)
    key = (ver or id(panel), str(library or ""), len(ids), _library_sig(library) if ver is not None else ())
    hit = _FS_CACHE.get(key)
    if hit is not None and (ver is not None or hit[0] is panel):   # an id-keyed entry keeps its panel alive, so the id is not reused
        return hit[1]
    facts = panel.ad_facts
    by: dict[str, dict[str, Any]] = {}
    if facts is not None and not facts.empty and "ad_id" in facts:
        for r in facts.drop_duplicates("ad_id").to_dict("records"):
            by[str(r["ad_id"])] = r
    raw = [raw_creative(by.get(a, {})) for a in ids]
    n = len(ids)
    vocab: dict[str, dict[str, int]] = {}
    blocks: dict[str, np.ndarray] = {}
    has: dict[str, np.ndarray] = {}
    for b, fn in (("shape", lambda r: [f"format={r['format']}", f"band={r['band']}"]),
                  ("tags", lambda r: [f"{k}={v}" for k, v in r["tags"].items()]),
                  ("audience", lambda r: [f"{k}={v}" for k, v in r["audience"].items()])):
        keys = [fn(r) for r in raw]
        voc = {k: j for j, k in enumerate(sorted({k for ks in keys for k in ks}))}
        m = np.zeros((n, max(len(voc), 1)))
        for i, ks in enumerate(keys):
            for k in ks:
                m[i, voc[k]] = 1.0
        vocab[b] = voc
        blocks[b] = _unit(m)
        has[b] = m.any(axis=1)
    tf = np.zeros((n, HASH_DIM))
    for i, r in enumerate(raw):
        for t in _tokens(r["text"]):
            tf[i, zlib.crc32(t.encode()) % HASH_DIM] += 1.0
    df = (tf > 0).sum(axis=0)
    idf = np.log1p(n / (1.0 + df))
    blocks["words"] = _unit(np.log1p(tf) * idf)
    has["words"] = tf.any(axis=1)
    emb, thumbs, note = _library_embeddings(Path(library) if library else None, ids)
    if emb:
        dim = len(next(iter(emb.values())))
        e = np.zeros((n, dim))
        for i, a in enumerate(ids):
            if a in emb and len(emb[a]) == dim:
                e[i] = emb[a]
        blocks["embed"] = _unit(e)
        has["embed"] = e.any(axis=1)
    fs = FeatureSet(ids=ids, blocks=blocks, has=has, vocab=vocab, idf=idf, raw=raw, embed_note=note, thumbs=thumbs)
    if ver is not None:   # the same brand on older data is not asked for again
        for k in [k for k in _FS_CACHE if isinstance(k[0], tuple) and k[0][0] == ver[0] and k[1] == key[1] and k != key]:
            _FS_CACHE.pop(k, None)
    _FS_CACHE.pop(key, None)
    _FS_CACHE[key] = (panel, fs)
    while len(_FS_CACHE) > _FS_MAX:
        _FS_CACHE.pop(next(iter(_FS_CACHE)))
    return fs


# ================================================================== 2. outcomes, as of a day

@dataclass
class Outcomes:
    """Cumulative sums so any ad's first-days result can be read for any cut-off day."""
    first: np.ndarray        # ad launch day index (-1 never)
    camp_row: np.ndarray     # campaign grid row of each ad (-1 if unknown)
    camp_first: np.ndarray   # that campaign's first day (-1 unknown)
    a_s: np.ndarray
    a_r: np.ndarray
    a_k: np.ndarray
    c_s: np.ndarray
    c_r: np.ndarray
    pool: np.ndarray

    def window(self, idx: np.ndarray, end: np.ndarray) -> dict[str, np.ndarray]:
        """Ad and campaign spend and revenue from each ad's launch day to `end` (inclusive)."""
        a = self.first[idx]
        e = np.maximum(end, a)
        cr = self.camp_row[idx]
        ok = cr >= 0
        crs = np.where(ok, cr, 0)
        s = self.a_s[idx, e + 1] - self.a_s[idx, a]
        r = self.a_r[idx, e + 1] - self.a_r[idx, a]
        k = self.a_k[idx, e + 1] - self.a_k[idx, a]
        cs = np.where(ok, self.c_s[crs, e + 1] - self.c_s[crs, a], 0.0)
        cv = np.where(ok, self.c_r[crs, e + 1] - self.c_r[crs, a], 0.0)
        return {"spend": s, "rev": r, "orders": k, "c_spend": cs, "c_rev": cv, "days": e - a + 1}


def outcomes(p: Panel) -> Outcomes:
    g, cg = p.grids["ad"], p.grids["campaign"]
    def pad(m: np.ndarray) -> np.ndarray:
        return np.concatenate([np.zeros((m.shape[0], 1)), np.cumsum(m, axis=1)], axis=1)
    cr = np.array([cg.index.get(c, -1) for c in g.campaign], dtype=int)
    cf = np.array([int(cg.first_day[c]) if c >= 0 else -1 for c in cr], dtype=int)
    return Outcomes(first=np.asarray(g.first_day, dtype=int), camp_row=cr, camp_first=cf, a_s=pad(g.spend),
                    a_r=pad(g.revenue), a_k=pad(g.purchases), c_s=pad(cg.spend), c_r=pad(cg.revenue),
                    pool=np.array(g.pool))


def aov_asof(p: Panel, t: int) -> float:
    g = p.grids["ad"]
    k = float(g.purchases[:, : t + 1].sum())
    r = float(g.revenue[:, : t + 1].sum())
    return r / k if k > 0 and r > 0 else max(r, 1.0)


def rel_effect(w: dict[str, np.ndarray], m: float) -> dict[str, np.ndarray]:
    """r, evidence n, the campaign's ROAS over the same days, and whether the ad beat it."""
    rc = np.where(w["c_spend"] > 0, w["c_rev"] / np.maximum(w["c_spend"], 1e-9), 0.0)
    exp_rev = w["spend"] * rc
    r = np.log((w["rev"] + m) / (exp_rev + m))
    n = np.maximum(exp_rev, w["rev"]) / max(m, 1e-9)
    solo = (w["c_spend"] <= 0) | (w["spend"] >= SOLO_SHARE * np.maximum(w["c_spend"], 1e-9))
    roas = np.where(w["spend"] > 0, w["rev"] / np.maximum(w["spend"], 1e-9), 0.0)
    return {"r": r, "n": n, "camp_roas": rc, "solo": solo, "roas": roas, "beat": roas > rc}


def known_asof(p: Panel, oc: Outcomes, t: int, last: int | None = None) -> dict[str, Any]:
    """Every ad launched before day t, with its result from launch to min(launch + 13, last), last = t unless given
    (the live forecast passes the last settled day). Nothing after `last` is read."""
    last = min(t if last is None else last, p.n_days - 1)
    idx = np.flatnonzero((oc.first >= 0) & (oc.first < t) & (oc.first <= last) & (oc.camp_row >= 0))
    end = np.minimum(oc.first[idx] + WINDOW - 1, last)
    w = oc.window(idx, end)
    m = aov_asof(p, last)
    e = rel_effect(w, m)
    keep = ~e["solo"] & (w["spend"] > 0)
    return {"idx": idx[keep], "age": (t - oc.first[idx[keep]]).astype(float), "m": m,
            **{k: v[keep] for k, v in e.items()}, "spend": w["spend"][keep]}


# ================================================================== 3. the cold-start backtest

def _wauc(score: np.ndarray, label: np.ndarray, w: np.ndarray) -> float | None:
    pos, neg = label.astype(bool), ~label.astype(bool)
    if not pos.any() or not neg.any():
        return None
    sp, wp = score[pos], w[pos]
    sn, wn = score[neg], w[neg]
    o = np.argsort(sn)
    sn, wn = sn[o], wn[o]
    cw = np.concatenate([[0.0], np.cumsum(wn)])
    lo = np.searchsorted(sn, sp, side="left")
    hi = np.searchsorted(sn, sp, side="right")
    win = cw[lo] + 0.5 * (cw[hi] - cw[lo])
    tot = float(wp.sum() * wn.sum())
    return float(np.sum(wp * win) / tot) if tot > 0 else None


def _wspearman(a: np.ndarray, b: np.ndarray, w: np.ndarray) -> float | None:
    if len(a) < 3 or np.ptp(a) < 1e-12 or np.ptp(b) < 1e-12:
        return None
    ra = pd.Series(a).rank().to_numpy()
    rb = pd.Series(b).rank().to_numpy()
    w = w / w.sum()
    ma, mb = np.sum(w * ra), np.sum(w * rb)
    cov = np.sum(w * (ra - ma) * (rb - mb))
    va, vb = np.sum(w * (ra - ma) ** 2), np.sum(w * (rb - mb) ** 2)
    return float(cov / math.sqrt(va * vb)) if va > 0 and vb > 0 else None


def _wq(x: np.ndarray, w: np.ndarray, qs: list[float]) -> list[float]:
    o = np.argsort(x)
    cw = np.cumsum(w[o])
    if not len(x) or cw[-1] <= 0:
        return [0.0 for _ in qs]
    cw = cw / cw[-1]
    return [float(np.interp(q, cw, x[o])) for q in qs]


@dataclass
class _Cases:
    """Every (origin, new ad) pair with its K_MAX nearest as-of neighbours, padded."""
    origin: np.ndarray
    ad: np.ndarray
    spend: np.ndarray
    rev: np.ndarray
    camp_roas: np.ndarray
    camp_fc: np.ndarray       # the Oracle's campaign ROAS forecast at the origin
    be: np.ndarray
    m: np.ndarray
    r: np.ndarray
    beat: np.ndarray
    pool_mean: np.ndarray
    nb_sim: np.ndarray        # (n, K_MAX)
    nb_r: np.ndarray
    nb_n: np.ndarray
    nb_age: np.ndarray
    nb_beat: np.ndarray
    nb_be: np.ndarray         # neighbour beat break-even (as-of)
    nb_ok: np.ndarray
    nb_idx: np.ndarray

    def __len__(self) -> int:
        return len(self.ad)


K_MAX = max(GRID_K)


def _cases(p: Panel, params: Params, fs: FeatureSet, oc: Outcomes, orig: list[int]) -> _Cases:
    S = fs.sim_matrix()
    last_ok = p.n_days - 1 - B.SETTLE_DAYS
    rows: dict[str, list] = {k: [] for k in _Cases.__dataclass_fields__}
    for t in orig:
        tgt = np.flatnonzero((oc.first > t) & (oc.first <= t + 7) & (oc.first + WINDOW - 1 <= last_ok)
                             & (oc.camp_row >= 0))
        if not len(tgt):
            continue
        w = oc.window(tgt, oc.first[tgt] + WINDOW - 1)
        m = aov_asof(p, t)
        e = rel_effect(w, m)
        keep = ~e["solo"] & (w["spend"] > 0)
        if not keep.any():
            continue
        tgt = tgt[keep]
        w = {k: v[keep] for k, v in w.items()}
        e = {k: v[keep] for k, v in e.items()}
        kn = known_asof(p, oc, t)
        be = p.breakeven(t)
        fc, _ = M.forecast(p, t, WINDOW, params, "campaign")
        for jj, i in enumerate(tgt):
            pool = oc.pool[i]
            same = oc.pool[kn["idx"]] == pool
            cand = kn["idx"][same]
            nw = kn["n"][same] / (kn["n"][same] + N_PRIOR)
            pm = float(np.sum(nw * kn["r"][same]) / np.sum(nw)) if len(cand) and nw.sum() > 0 else 0.0
            sims = S[i, cand]
            o = np.argsort(-sims, kind="stable")[:K_MAX]
            pad = K_MAX - len(o)
            def pk(v: np.ndarray, fill: float = 0.0) -> np.ndarray:
                return np.concatenate([np.asarray(v, dtype=float)[o], np.full(pad, fill)])
            rows["origin"].append(t)
            rows["ad"].append(i)
            rows["spend"].append(w["spend"][jj])
            rows["rev"].append(w["rev"][jj])
            rows["camp_roas"].append(e["camp_roas"][jj])
            rows["camp_fc"].append(float(fc[oc.camp_row[i]]) if oc.camp_row[i] >= 0 else 0.0)
            rows["be"].append(be)
            rows["m"].append(m)
            rows["r"].append(e["r"][jj])
            rows["beat"].append(bool(e["beat"][jj]))
            rows["pool_mean"].append(pm)
            rows["nb_sim"].append(pk(sims))
            rows["nb_r"].append(pk(kn["r"][same]))
            rows["nb_n"].append(pk(kn["n"][same]))
            rows["nb_age"].append(pk(kn["age"][same], 1e6))
            rows["nb_beat"].append(pk(kn["beat"][same]))
            rows["nb_be"].append(pk(kn["roas"][same] >= be if be > 0 else np.zeros(len(cand))))
            rows["nb_ok"].append(np.concatenate([np.ones(len(o)), np.zeros(pad)]).astype(bool))
            rows["nb_idx"].append(np.concatenate([cand[o], np.full(pad, -1)]).astype(int))
    if not rows["ad"]:
        z = np.zeros(0)
        zz = np.zeros((0, K_MAX))
        return _Cases(z, z.astype(int), z, z, z, z, z, z, z, z.astype(bool), z, zz, zz, zz, zz, zz, zz,
                      zz.astype(bool), zz.astype(int))
    return _Cases(**{k: np.asarray(v) for k, v in rows.items()})


def _knn_weights(c: _Cases | dict[str, np.ndarray], K: int, T: float, h: float) -> np.ndarray:
    get = (lambda k: getattr(c, k)) if isinstance(c, _Cases) else c.__getitem__
    sim, n, age, ok = get("nb_sim"), get("nb_n"), get("nb_age"), get("nb_ok")
    mask = ok & (np.arange(sim.shape[1])[None, :] < K)
    return np.exp((sim - 1.0) / T) * np.power(0.5, age / h) * (n / (n + N_PRIOR)) * mask


def _knn_predict(c: _Cases, K: int, T: float, kappa: float, h: float) -> tuple[np.ndarray, np.ndarray]:
    w = _knn_weights(c, K, T, h)
    num, den = (w * c.nb_r).sum(axis=1), w.sum(axis=1) + kappa
    return np.where(den > 0, num / np.maximum(den, 1e-300), 0.0), w


def _rev_hat(c: _Cases, rhat: np.ndarray, roas: np.ndarray) -> np.ndarray:
    return np.maximum((c.spend * roas + c.m) * np.exp(rhat) - c.m, 0.0)


def _metrics(c: _Cases, rhat: np.ndarray) -> dict[str, Any]:
    if not len(c):
        return {"ads": 0}
    w = c.spend
    act = c.rev
    pc = _rev_hat(c, rhat, c.camp_roas)
    pf = _rev_hat(c, rhat, c.camp_fc)
    tot = float(act.sum())
    abs_roas = c.camp_fc * np.exp(rhat)
    real_roas = c.rev / np.maximum(c.spend, 1e-9)
    beat_be = (real_roas >= c.be) & (c.be > 0)
    out = {
        "ads": int(len(c)), "origins": int(len(np.unique(c.origin))), "spend": round(float(w.sum())),
        "spearman_r": _wspearman(rhat, c.r, w),
        "spearman_roas": _wspearman(abs_roas, real_roas, w),
        "auc_beats_campaign": _wauc(rhat, c.beat, w),
        "auc_beats_breakeven": _wauc(abs_roas, beat_be, w),
        "wape_creative": float(np.abs(pc - act).sum() / tot) if tot > 0 else None,
        "wape_full": float(np.abs(pf - act).sum() / tot) if tot > 0 else None,
        "bias_creative": float((pc.sum() - tot) / tot) if tot > 0 else None,
        "share_beat_campaign": round(float(np.sum(w * c.beat) / w.sum()), 3) if w.sum() > 0 else None,
    }
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()}


def _hit_buckets(c: _Cases, w: np.ndarray, beat_nb: np.ndarray, actual: np.ndarray) -> list[dict[str, Any]]:
    """When similar ads said 'x in 10 beat it', how many new ads really did?"""
    tot = w.sum(axis=1)
    hr = np.where(tot > 0, (w * beat_nb).sum(axis=1) / np.maximum(tot, 1e-12), np.nan)
    out = []
    for k, lo in enumerate((0.0, 0.2, 0.4, 0.6, 0.8)):
        m = (hr >= lo) & (hr < lo + 0.2) if k < 4 else (hr >= lo)
        sp = c.spend[m]
        out.append({"similar_ads_said": f"{k * 2} to {k * 2 + 2} in 10", "ads": int(m.sum()),
                    "really_beat_by_spend": round(float(np.sum(sp * actual[m]) / sp.sum()), 3) if sp.sum() > 0 else None,
                    "really_beat_by_count": round(float(np.mean(actual[m])), 3) if m.any() else None})
    return out


def _subset(c: _Cases, m: np.ndarray) -> _Cases:
    return _Cases(**{k: getattr(c, k)[m] for k in _Cases.__dataclass_fields__})


def existing_vs_new(p: Panel, oc: Outcomes | None = None, t_end: int | None = None, pool: str = "prospecting",
                    seed: int = 7) -> dict[str, Any]:
    """First-14-day ROAS of ads launched into a campaign that has run for 14+ days vs ads in a campaign that started
    within 3 days, inside one funnel pool. Returned as a multiplier for 'new campaign', shrunk toward 1 by sample size.
    Observational: new campaigns are often sale or launch pushes, so days in sale windows are left out first."""
    oc = oc or outcomes(p)
    t_end = p.n_days - 1 - B.SETTLE_DAYS if t_end is None else t_end
    idx = np.flatnonzero((oc.first >= 0) & (oc.first + WINDOW - 1 <= t_end) & (oc.camp_first >= 0) & (oc.pool == pool))
    if not len(idx):
        return {"pool": pool, "multiplier": 1.0, "low": 1.0, "high": 1.0, "n_new": 0, "n_existing": 0,
                "words": "Not enough launches yet to measure this."}
    w = oc.window(idx, oc.first[idx] + WINDOW - 1)
    age = oc.first[idx] - oc.camp_first[idx]
    ev = np.array([float(p.event_day[a : a + WINDOW].mean()) for a in oc.first[idx]])
    res: dict[str, Any] = {}
    rng = np.random.default_rng(seed)
    for name, base in (("normal_days", ev < 0.3), ("all_days", np.ones(len(idx), dtype=bool))):
        new = base & (age >= 0) & (age <= NEW_CAMP_DAYS) & (w["spend"] > 0)
        old = base & (age > OLD_CAMP_DAYS) & (w["spend"] > 0)
        nn, no = int(new.sum()), int(old.sum())
        if nn < 3 or no < 3 or w["spend"][new].sum() <= 0 or w["spend"][old].sum() <= 0:
            res[name] = {"n_new": nn, "n_existing": no, "multiplier": 1.0, "low": 1.0, "high": 1.0}
            continue
        def ratio(a: np.ndarray, b: np.ndarray) -> float:
            ra = w["rev"][a].sum() / max(w["spend"][a].sum(), 1e-9)
            rb = w["rev"][b].sum() / max(w["spend"][b].sum(), 1e-9)
            return math.log(max(ra, 1e-3) / max(rb, 1e-3))
        ni, oi = np.flatnonzero(new), np.flatnonzero(old)
        lr = ratio(ni, oi)
        boots = [ratio(rng.choice(ni, len(ni)), rng.choice(oi, len(oi))) for _ in range(400)]
        aov = aov_asof(p, t_end)
        n = min(w["rev"][ni].sum(), w["rev"][oi].sum()) / max(aov, 1e-9)    # orders' worth in the smaller group
        sh = n / (n + 30.0)
        lo, hi = np.quantile(boots, [0.1, 0.9])
        res[name] = {"n_new": nn, "n_existing": no, "raw_ratio": round(math.exp(lr), 3),
                     "spend_new": round(float(w["spend"][ni].sum())), "spend_existing": round(float(w["spend"][oi].sum())),
                     "roas_new": round(float(w["rev"][ni].sum() / w["spend"][ni].sum()), 2),
                     "roas_existing": round(float(w["rev"][oi].sum() / w["spend"][oi].sum()), 2),
                     "orders_worth_smaller_group": round(float(n), 1),
                     "multiplier": round(math.exp(sh * lr), 3), "low": round(math.exp(sh * lo), 3),
                     "high": round(math.exp(sh * hi), 3), "shrink": round(sh, 3)}
    nd = res["normal_days"]
    head = nd if nd.get("orders_worth_smaller_group", 0) >= 10 else res["all_days"]
    mult = float(head["multiplier"])
    pct = (mult - 1.0) * 100
    words = (f"Ads put into a brand-new {POOL_LABEL.get(pool, pool).lower()} campaign earned about "
             f"{abs(pct):.0f}% {'less' if pct < 0 else 'more'} ROAS in their first 14 days than ads added to a campaign "
             f"that had already run for 2+ weeks ({head['n_new']} new vs {head['n_existing']} existing, after "
             "shrinking toward no difference). New campaigns are often sale pushes, so read it as a rough guide.")
    if abs(pct) < 3:
        words = "New and existing campaigns gave about the same first-14-day ROAS here."
    if float(head.get("orders_worth_smaller_group", 0)) < 10:
        words += (" This account rarely adds new ads to campaigns that are already running, so there is very little "
                  "to compare with and the effect is held close to no difference.")
    return {"pool": pool, "multiplier": mult, "low": head["low"], "high": head["high"], "n_new": head["n_new"],
            "n_existing": head["n_existing"], "used": "normal_days" if head is res["normal_days"] else "all_days",
            "detail": res, "words": words}


def cold_start_backtest(panel: Panel, params: Params, *, features: FeatureSet | None = None,
                        library: Path | str | None = None, keep_rows: bool = False) -> dict[str, Any]:
    """Stand on each validation and holdout Monday, take every ad launched in the next 7 days, and predict its
    first-14-day ROAS relative to its campaign from ads launched before that Monday only (same funnel pool).
    Compares (a) zero, (b) the pool's average r, (c) the kNN prior. K, T, kappa and h are tuned on validation."""
    import time
    t0 = time.time()
    p = panel
    if p.is_empty() or "ad" not in p.grids:
        return {"ok": False, "reason": "No ad data yet."}
    fs = features or creative_features(p, library)
    oc = outcomes(p)
    sp = B.split(B.origins(p))
    cv, ch = _cases(p, params, fs, oc, sp["validation"]), _cases(p, params, fs, oc, sp["holdout"])
    best, best_l, tried = dict(DEFAULT_KNN), float("inf"), 0
    if len(cv):
        for K in GRID_K:
            for T in GRID_T:
                for h in GRID_HALF:
                    w = _knn_weights(cv, K, T, h)
                    num, den = (w * cv.nb_r).sum(axis=1), w.sum(axis=1)
                    for kappa in GRID_KAPPA:
                        rh = num / (den + kappa) if kappa > 0 else np.where(den > 0, num / np.maximum(den, 1e-300), 0.0)
                        pc = _rev_hat(cv, rh, cv.camp_roas)
                        loss = float(np.abs(pc - cv.rev).sum() / max(cv.rev.sum(), 1e-9))
                        tried += 1
                        if loss < best_l - 1e-6:
                            best_l, best = loss, {"K": K, "T": T, "kappa": kappa, "recency_half_life": h}
    out_split: dict[str, Any] = {}
    resid: dict[str, Any] = dict(DEFAULT_RESID)
    hit: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []
    for name, c in (("validation", cv), ("holdout", ch)):
        if not len(c):
            out_split[name] = {"zero": {"ads": 0}, "pool_mean": {"ads": 0}, "knn": {"ads": 0}}
            continue
        rk, w = _knn_predict(c, best["K"], best["T"], best["kappa"], best["recency_half_life"])
        out_split[name] = {"zero": _metrics(c, np.zeros(len(c))), "pool_mean": _metrics(c, c.pool_mean),
                           "knn": _metrics(c, rk)}
        by_pool = {}
        for pl in sorted(set(oc.pool[c.ad])):
            m = oc.pool[c.ad] == pl
            sub = _subset(c, m)
            by_pool[pl] = {"ads": int(m.sum()), "knn": _metrics(sub, rk[m]), "pool_mean": _metrics(sub, c.pool_mean[m])}
        out_split[name]["by_pool"] = by_pool
        real_roas = c.rev / np.maximum(c.spend, 1e-9)
        if name == "validation":
            e = c.r - rk
            levels = [round(x, 2) for x in np.arange(0.05, 0.96, 0.05)]
            resid = {"levels": levels, "q": [round(v, 4) for v in _wq(e, c.spend, levels)], "ads": int(len(c))}
        else:
            hit = {"beat_campaign": _hit_buckets(c, w, c.nb_beat, c.beat),
                   "beat_breakeven": _hit_buckets(c, w, c.nb_be, (real_roas >= c.be) & (c.be > 0))}
        if keep_rows:
            g = p.grids["ad"]
            for j in range(len(c)):
                rows.append({"split": name, "origin": int(c.origin[j]), "origin_date": p.days[int(c.origin[j])].date().isoformat(),
                             "ad_id": g.ids[int(c.ad[j])], "launch": int(oc.first[int(c.ad[j])]),
                             "r": float(c.r[j]), "r_hat": float(rk[j]), "pool_mean": float(c.pool_mean[j]),
                             "neighbours": [g.ids[k] for k in c.nb_idx[j][: best["K"]] if k >= 0],
                             "neighbour_launch": [int(oc.first[k]) for k in c.nb_idx[j][: best["K"]] if k >= 0]})
    words = _verdict(out_split.get("validation") or {}, out_split.get("holdout") or {})
    evidence = {}
    for name, c in (("validation", cv), ("holdout", ch)):
        if len(c):
            orders = c.spend * c.camp_roas / np.maximum(c.m, 1e-9)
            evidence[name] = {"median_first14_spend": round(float(np.median(c.spend))),
                              "share_of_ads_under_one_order": round(float(np.mean(orders < 1)), 3),
                              "ads_with_3_orders_or_more": int(np.sum(orders >= 3)),
                              "one_order_value": round(float(np.median(c.m)))}
    rep = {
        "ok": True, "made_at": datetime.now().isoformat(timespec="seconds"),
        "data_to": p.days[-1].date().isoformat(), "window_days": WINDOW,
        "how": ("For each Monday in the validation and holdout weeks, every ad launched in the next 7 days is "
                "predicted from ads launched before that Monday only, in the same funnel pool. We predict how much "
                "better or worse the ad does than its own campaign over its first 14 days, then compare with what "
                "really happened."),
        "features": fs.describe(),
        "splits": {k: {"origins": len(v), "from": p.days[v[0]].date().isoformat() if v else None,
                       "to": p.days[v[-1]].date().isoformat() if v else None,
                       "ads": int(len(cv if k == "validation" else ch)) if k != "train" else None}
                   for k, v in sp.items()},
        "tuned": {**best, "validation_wape_creative": round(best_l, 4) if best_l < float("inf") else None,
                  "tried": tried},
        "validation": out_split.get("validation"), "holdout": out_split.get("holdout"),
        "hit_rate": hit, "residuals": resid,
        "existing_vs_new": existing_vs_new(p, oc),
        "verdict": words, "evidence": evidence, "seconds": round(time.time() - t0, 1),
    }
    if keep_rows:
        rep["rows"] = rows
    return rep


def _verdict(val: dict[str, Any], hold: dict[str, Any]) -> dict[str, Any]:
    """Plain answers from the holdout (the number we quote), with the validation weeks as a stability check.
    PRD 19 phase O5 passes when the holdout rank correlation is above 0 and the kNN beats the pool average on
    revenue error."""
    hk, hp, hz = hold.get("knn") or {}, hold.get("pool_mean") or {}, hold.get("zero") or {}
    vk = val.get("knn") or {}
    rk, rp, rv = hk.get("spearman_r"), hp.get("spearman_r"), vk.get("spearman_r")
    wk, wp, wz = hk.get("wape_creative"), hp.get("wape_creative"), hz.get("wape_creative")
    rank_ok = rk is not None and rk > 0
    stable = rk is not None and rk >= 0.05 and rv is not None and rv >= 0.05
    rank_beats_pool = rk is not None and (rp is None or rk > rp)
    wape_beats_pool = wk is not None and wp is not None and wk < wp
    wape_beats_zero = wk is not None and wz is not None and wk < wz
    lines = []
    if rk is None:
        lines.append("There were too few new ads in the holdout weeks to judge the ranking.")
    elif rank_ok:
        how = "clearly" if rk >= 0.3 else "a little"
        lines.append(f"On the holdout weeks, similar past ads put new ads in the right order {how} better than chance "
                     f"(rank correlation {rk:+.2f}; 0 is a coin flip, 1 is perfect).")
    else:
        lines.append(f"On the holdout weeks, similar past ads did not rank new ads better than chance "
                     f"(rank correlation {rk:+.2f}).")
    if rv is not None and rk is not None and not stable:
        lines.append(f"On the earlier validation weeks the same settings scored {rv:+.2f}, so the edge is not steady. "
                     "Treat creative forecasts as wide guesses.")
    if wk is not None and wp is not None and wz is not None:
        lines.append(f"Revenue error given the real campaign ROAS: {wk * 100:.0f}% with similar ads, {wp * 100:.0f}% "
                     f"with the pool average, {wz * 100:.0f}% with 'an average ad'.")
    return {"rank_above_zero": bool(rank_ok), "rank_above_zero_both_splits": bool(stable),
            "knn_rank_beats_pool_mean": bool(rank_beats_pool), "knn_wape_beats_pool_mean": bool(wape_beats_pool),
            "knn_wape_beats_zero": bool(wape_beats_zero),
            "passes_prd_o5": bool(rank_ok and wape_beats_pool), "words": lines}


def coldstart_path(root: Path) -> Path:
    return store.path(root).parent / "coldstart.json"


def load_coldstart(root: Path) -> dict[str, Any] | None:
    f = coldstart_path(Path(root))
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def coldstart_report(root: Path, refresh: bool = False, panel: Panel | None = None,
                     library: Path | str | None = None) -> dict[str, Any]:
    """The cached cold-start report, recomputed when asked or missing."""
    root = Path(root)
    if not refresh:
        rep = load_coldstart(root)
        if rep:
            return rep
    from core.oracle.train import current_params
    p = panel or load(root)
    params, _ = current_params(root)
    rep = cold_start_backtest(p, params, library=library or root)
    if rep.get("ok"):
        coldstart_path(root).write_text(json.dumps(rep, default=_json_default), encoding="utf-8")
    return rep


def _json_default(o: Any) -> Any:
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return str(o)


# ================================================================== 4. forecast one new creative

_SCAN_MAP = {
    "talent": ("el_talent", {"female_model": "model", "male_model": "model", "lifestyle_model": "model",
                             "hands_only": "hands_only", "customer_endorsement": "creator_ugc",
                             "founder_presenter": "founder_or_staff", "none_product_focus": "none",
                             "none_product_only": "none", "none_detected": "none"}),
    "shoot_style": ("el_v2_shoot_style", {"ugc_testimonial": "ugc_phone", "studio_product": "professional_commercial",
                                          "graphic_promo": "motion_graphics"}),
    "angle": ("el_angle", {"social_proof": "trust_proof", "urgency_offer": "price_deal", "gifting_occasion": "gift",
                           "founder_story": "craft_quality"}),
    "hook_type": ("el_hook_type", {"social_proof_quote": "testimonial_review", "founder_direct_camera": "founder_or_maker",
                                   "offer_callout": "text_question"}),
}


def _from_scan(scan: dict[str, Any]) -> dict[str, Any]:
    """An upload_sim scan in the panel's words. Only clear matches are mapped; the rest goes in as text."""
    row: dict[str, Any] = {"format": "video" if scan.get("format") == "video" else "single_image",
                           "el_aspect_ratio": scan.get("aspect_ratio"),
                           "primary_text": scan.get("primary_text") or "", "headline": scan.get("headline") or ""}
    for k, (col, mp) in _SCAN_MAP.items():
        v = str(scan.get(k) or "")
        if v in mp:
            row[col] = mp[v]
    if scan.get("offer_present") is False:
        row["el_offer_type"] = "none"
    row["description"] = " ".join(str(scan.get(k) or "") for k in ("visual_summary", "suggested_hook", "product_category"))
    return row


def _ad_like_row(ad_like: dict[str, Any], fs: FeatureSet) -> dict[str, Any]:
    """Accept panel column names, or short names (hook_type -> el_hook_type, setting -> el_v2_setting)."""
    tag_cols = {k.split("=", 1)[0] for k in (fs.vocab.get("tags") or {})}
    row: dict[str, Any] = {}
    for k, v in (ad_like or {}).items():
        if k in ("format", "primary_text", "headline", "description", "audience_type", "age_range", "gender_target",
                 "video_lengths_s", "video_length_s") or str(k).startswith("el_"):
            row[k] = v
        elif f"el_{k}" in tag_cols:
            row[f"el_{k}"] = v
        elif f"el_v2_{k}" in tag_cols:
            row[f"el_v2_{k}"] = v
    return row


def _dates(p: Panel, start: str | None, end: str | None) -> tuple[date, date, int, int]:
    last = p.days[-1].date()
    s = date.fromisoformat(start) if start else last + timedelta(days=1)
    e = date.fromisoformat(end) if end else s + timedelta(days=WINDOW - 1)
    if e < s:
        s, e = e, s
    s = max(s, last + timedelta(days=1))
    e = min(max(e, s), s + timedelta(days=89))
    return s, e, (e - s).days + 1, (s - last).days


def _resid_sampler(cold: dict[str, Any] | None, rng: np.random.Generator, n: int) -> np.ndarray:
    """New-ad error in log terms (real r minus predicted r), drawn from the validation weeks' spend-weighted spread."""
    rs = (cold or {}).get("residuals") or DEFAULT_RESID
    lv = np.asarray(rs.get("levels") or DEFAULT_RESID["levels"], dtype=float)
    q = np.asarray(rs.get("q") or DEFAULT_RESID["q"], dtype=float)
    return np.interp(rng.uniform(0.0, 1.0, n), lv, q)


def _camp_sampler(report: dict[str, Any], h: int, size28: float, rng: np.random.Generator, n: int) -> np.ndarray:
    """Campaign forecast error (actual / predicted revenue) from the main backtest's calibration: p10, p50 and p90
    are matched exactly, with short straight tails beyond them."""
    cal = (report or {}).get("calibration") or {}
    q = B.apply_ranges(cal, "campaign", h, np.array([1.0]), np.array([size28]))[0] if cal else np.array([0.6, 1.0, 1.5])
    q10, q90 = max(float(q[0]), 0.0), max(float(q[2]), 1.0)
    pts = np.array([0.5 * q10, q10, 1.0, q90, q90 + 0.5 * (q90 - 1.0)])
    return np.interp(rng.uniform(0.0, 1.0, n), [0.0, 0.1, 0.5, 0.9, 1.0], pts)


def _noise(report: dict[str, Any], cold: dict[str, Any] | None, h: int, size28: float,
           rng: np.random.Generator, n: int = DRAWS) -> np.ndarray:
    """Multipliers around the point forecast: campaign error x new-ad error, rescaled so the middle (p50) stays the
    model's own forecast (as on the Live tab) and only the spread comes from the two backtests."""
    x = _camp_sampler(report, h, size28, rng, n) * np.exp(_resid_sampler(cold, rng, n))
    med = float(np.median(x))
    return x / med if med > 0 else x


def _qd(x: np.ndarray, nd: int = 0) -> dict[str, float]:
    a, b, c = np.quantile(x, [0.1, 0.5, 0.9])
    f = (lambda v: round(float(v), nd)) if nd else (lambda v: float(round(float(v))))
    return {"p10": f(a), "p50": f(b), "p90": f(c)}


def _summ(roas: np.ndarray, spend: np.ndarray, margin: float) -> dict[str, Any]:
    rev = roas * spend
    gp = rev * margin - spend
    return {"spend": _qd(spend), "roas": _qd(roas, 2), "revenue": _qd(rev), "gross_profit": _qd(gp),
            "poas": _qd(roas * margin, 2)}


def _breakdown(root: Path, campaign_ids: list[str], since: date) -> dict[str, list[dict[str, Any]]]:
    """Placement, age and gender mix of some campaigns since a day (spend share and ROAS), from the raw breakdowns."""
    out: dict[str, list[dict[str, Any]]] = {"placement": [], "age": [], "gender": []}
    if not campaign_ids:
        return out
    try:
        con = open_warehouse(root)
    except Exception:
        return out
    qs = ",".join("?" for _ in campaign_ids)
    sqls = {
        "placement": ("select publisher_platform || ' / ' || platform_position as k, sum(try_cast(spend as double)) as spend, "
                      "sum(try_cast(purchase_value as double)) as revenue from raw.meta_campaign_daily_by_placement "
                      f"where cast(campaign_id as varchar) in ({qs}) and try_cast(date_start as date) >= ? group by 1",
                      [*campaign_ids, since]),
        "age": ("select age as k, sum(try_cast(spend as double)) as spend, sum(try_cast(purchase_value as double)) as revenue "
                f"from raw.meta_campaign_monthly_by_age_gender where cast(campaign_id as varchar) in ({qs}) and month >= ? "
                "group by 1", [*campaign_ids, since.strftime("%Y-%m")]),
        "gender": ("select gender as k, sum(try_cast(spend as double)) as spend, sum(try_cast(purchase_value as double)) as revenue "
                   f"from raw.meta_campaign_monthly_by_age_gender where cast(campaign_id as varchar) in ({qs}) and month >= ? "
                   "group by 1", [*campaign_ids, since.strftime("%Y-%m")]),
    }
    try:
        for kind, (sql, args) in sqls.items():
            try:
                df = con.execute(sql, args).df()
            except Exception:
                continue
            for col in ("spend", "revenue"):
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
            df = df[df["spend"] > 0]
            tot = float(df["spend"].sum()) if len(df) else 0.0
            for r in df.sort_values("spend", ascending=False).itertuples(index=False):
                sp, rv = float(r.spend or 0), float(r.revenue or 0)
                out[kind].append({"key": str(r.k), "spend": round(sp), "share": round(sp / tot, 3) if tot else 0.0,
                                  "roas": round(rv / sp, 2) if sp else 0.0})
    finally:
        con.close()
    return out


def _levers(mix: dict[str, list[dict[str, Any]]], optimizations: dict[str, Any] | None, b: float) -> list[dict[str, Any]]:
    """Each ticked exclusion as a 'test idea' with two bounds (the same idea as the Live tab): drop = that spend and
    its revenue go away; reallocate = Meta moves the spend to what is left, which earns b x its average ROAS."""
    opt = dict(optimizations or {})
    alias = {"exclude_placements": "placement", "placements": "placement", "ages": "age", "genders": "gender"}
    ex: dict[str, list[str]] = {}
    for k, v in opt.items():
        kind = alias.get(k, k)
        if kind in ("placement", "age", "gender") and isinstance(v, (list, tuple)) and v:
            ex.setdefault(kind, []).extend(str(x) for x in v)
    out = []
    for kind, keys in ex.items():
        items = {it["key"]: it for it in mix.get(kind, [])}
        tot_s = sum(it["spend"] for it in items.values())
        tot_r = sum(it["spend"] * it["roas"] for it in items.values())
        ex_s = sum(items[k]["spend"] for k in keys if k in items)
        ex_r = sum(items[k]["spend"] * items[k]["roas"] for k in keys if k in items)
        if tot_s <= 0 or ex_s <= 0 or ex_s >= tot_s or tot_r <= 0:
            out.append({"kind": kind, "excluded": keys, "label": "Test idea", "measured": False,
                        "note": "No recent spend on these in the matching campaigns, so there is nothing to measure."})
            continue
        sh_s, sh_r = ex_s / tot_s, ex_r / tot_r
        rest_roas, avg = (tot_r - ex_r) / (tot_s - ex_s), tot_r / tot_s
        lo = {"spend_mult": round(1 - sh_s, 4), "revenue_mult": round(1 - sh_r, 4)}
        hi = {"spend_mult": 1.0, "revenue_mult": round(1 - sh_r + sh_s * b * rest_roas / avg, 4)}
        lo["roas_mult"] = round(lo["revenue_mult"] / max(lo["spend_mult"], 1e-9), 4)
        hi["roas_mult"] = hi["revenue_mult"]
        out.append({"kind": kind, "excluded": keys, "label": "Test idea", "measured": True,
                    "share_of_spend": round(sh_s, 3), "share_of_revenue": round(sh_r, 3),
                    "excluded_roas": round(ex_r / ex_s, 2), "rest_roas": round(rest_roas, 2),
                    "low": lo, "high": hi,
                    "note": "Low bound: that spend and its sales simply go away. High bound: Meta moves the spend to "
                            "what is left. The truth is usually in between. Run it as a test and the Oracle will "
                            "score it."})
    return out


def _brand_dirs(root: Path, library: Path | str | None) -> Path:
    return Path(library) if library else Path(root)


def forecast_creative(root: Path | str, *, ad_like: dict | None = None, files: list | None = None,
                      campaign_id: str | None = None, new_campaign: bool = False, daily_budget: float = 0.0,
                      start: str | None = None, end: str | None = None, optimizations: dict | None = None,
                      panel: Panel | None = None, library: Path | str | None = None, seed: int = 11) -> dict[str, Any]:
    """Forecast a new creative over [start, end] at daily_budget: inside campaign_id, or in a new campaign."""
    from core.oracle.train import current_params
    root = Path(root)
    p = panel or load(root)
    if p.is_empty() or "ad" not in p.grids:
        return {"ok": False, "reason": "No ad data yet for this channel."}
    params, raw = current_params(root)
    report = store.load_report(root) or {}
    cold = load_coldstart(root)
    knn = {k: (cold or {}).get("tuned", {}).get(k, v) for k, v in DEFAULT_KNN.items()}
    fs = creative_features(p, _brand_dirs(root, library))
    oc = outcomes(p)
    g, cg = p.grids["ad"], p.grids["campaign"]
    t = p.n_days - 1
    s, e, h, off = _dates(p, start, end)
    # one break-even for the whole app: the brand's own (all costs after the product), else the order margin
    from core.console.api import breakeven
    be = breakeven(Path(root)) or p.breakeven(t)
    margin = 1.0 / be if be else (float(p.margin[t]) if p.n_days else 0.2)
    b = float(((raw or {}).get("budget_b") or {}).get("b") or DEFAULT_B)
    notes: list[str] = []

    # ---- the creative, in the panel's words
    scans: list[dict[str, Any]] = []
    self_idx: int | None = None
    q: dict[str, np.ndarray | None]
    if files:
        from core.engine.ai_writer import ai_on
        from core.sim.upload_sim import scan_uploaded_creative
        vecs = []
        for f in files[:20]:
            sc = scan_uploaded_creative(root, f, allow_api=ai_on())
            scans.append({"name": sc.get("name"), "format": sc.get("format"), "aspect_ratio": sc.get("aspect_ratio"),
                          "scan_source": sc.get("scan_source"), "visual_summary": sc.get("visual_summary"),
                          "hook_type": sc.get("hook_type"), "angle": sc.get("angle"), "talent": sc.get("talent")})
            vecs.append(fs.encode(raw_creative(_from_scan({**sc, **{k: (f or {}).get(k) for k in ("primary_text", "headline")
                                                                     if isinstance(f, dict) and f.get(k)}}))))
        q = {}
        for bk in ("shape", "tags", "words", "audience", "embed"):
            vs = [v[bk] for v in vecs if v.get(bk) is not None]
            q[bk] = _unit(np.mean(vs, axis=0)) if vs else None
        if any(sc.get("scan_source") == "offline_heuristic" for sc in scans):
            notes.append("The upload was read without AI (AI is off or no Gemini key), from its file name, size and "
                         "copy only. Similar-ad matches are rougher.")
        source = "files"
    elif ad_like and ad_like.get("ad_id") and str(ad_like["ad_id"]) in g.index:
        self_idx = g.index[str(ad_like["ad_id"])]
        q = fs.row(self_idx)
        source = "past_ad"
    elif ad_like:
        q = fs.encode(raw_creative(_ad_like_row(ad_like, fs)))
        source = "described"
    else:
        return {"ok": False, "reason": "Upload a creative or describe one (format, hook, copy)."}
    sims = fs.sim_to(q)

    # ---- where it runs
    camp_i = cg.index.get(str(campaign_id)) if campaign_id else None
    if campaign_id and camp_i is None:
        return {"ok": False, "reason": "That campaign is not in the data."}
    pool = cg.pool[camp_i] if camp_i is not None else str((ad_like or {}).get("pool") or "prospecting")
    if pool not in POOL_LABEL:
        pool = "prospecting"
    mode = "new" if (new_campaign or camp_i is None) else "existing"

    # ---- neighbours, as of today, same pool
    t_known = max(t - B.SETTLE_DAYS, 0)
    kn = known_asof(p, oc, t_known + 1, last=t_known)
    same = oc.pool[kn["idx"]] == pool
    if self_idx is not None:
        same &= kn["idx"] != self_idx
    cand = kn["idx"][same]
    order = np.argsort(-sims[cand], kind="stable")[: int(knn["K"])]
    nb = cand[order]
    sel = np.flatnonzero(same)[order]
    w = (np.exp((sims[nb] - 1.0) / float(knn["T"])) * np.power(0.5, kn["age"][sel] / float(knn["recency_half_life"]))
         * kn["n"][sel] / (kn["n"][sel] + N_PRIOR))
    rhat = float(np.sum(w * kn["r"][sel]) / (np.sum(w) + float(knn["kappa"]))) if len(nb) else 0.0
    hit_c = float(np.sum(w * kn["beat"][sel]) / np.sum(w)) if np.sum(w) > 0 else None
    hit_b = float(np.sum(w * (kn["roas"][sel] >= be)) / np.sum(w)) if np.sum(w) > 0 and be > 0 else None
    neighbours = []
    for jj, j in enumerate(nb[:5]):
        k = sel[jj]
        ci = oc.camp_row[j]
        neighbours.append({
            "ad_id": g.ids[j], "name": g.names[j], "campaign": cg.names[ci] if ci >= 0 else "",
            "similarity": round(float(sims[j]), 3), "launched": p.days[int(oc.first[j])].date().isoformat(),
            "first14_spend": round(float(kn["spend"][k])), "first14_roas": round(float(kn["roas"][k]), 2),
            "campaign_roas_same_days": round(float(kn["camp_roas"][k]), 2),
            "vs_campaign_pct": round((math.exp(float(kn["r"][k])) - 1) * 100, 1),
            "beat_campaign": bool(kn["beat"][k]), "beat_breakeven": bool(kn["roas"][k] >= be) if be > 0 else None,
            "days_seen": int(min(WINDOW, t_known - oc.first[j] + 1)),
            "thumbnail": fs.thumbs.get(g.ids[j]), "format": fs.raw[j]["format"],
        })

    # ---- campaign or pool baseline
    sts = M.states(p, t, params)
    share = p.event_share(s, e)
    cst = sts["campaign"]
    evn = existing_vs_new(p, oc, pool=pool)
    lifts = M.event_lift(p, t)
    ev_f = 1.0 + params.campaign.events * share * (lifts.get(pool, 1.0) - 1.0)
    pools = M.pool_roas(p, t, params.pool_half_life, params.campaign.events > 0)
    live = cst.live & np.array([q_ == pool for q_ in cg.pool])
    typical = float(np.median(cst.spend7[live] / 7.0)) if live.any() else max(daily_budget, 1.0)

    def new_base() -> float:
        # no budget curve here: a new campaign has no spend of its own to bend from, and the pool's ROAS already
        # mixes small and large campaigns
        return pools.get(pool, 0.0) * ev_f * float(evn["multiplier"])

    def existing_base(ci: int, daily: float) -> float:
        d = cst.spend7 / 7.0
        d = d.copy()
        d[ci] = d[ci] + daily
        roas, _ = M.forecast(p, t, h, params, "campaign", daily_spend=d, sts=sts, event_share=share, start_offset=off,
                             b_override=b)
        return float(roas[ci])

    spend_total = float(max(daily_budget, 0.0) * h)
    if spend_total <= 0:
        spend_total = float(typical * h)
        notes.append("No daily budget given, so the forecast uses a typical live campaign's daily spend in this pool.")
    daily = spend_total / h
    alts: dict[str, Any] = {}
    rng = np.random.default_rng(seed)
    for alt in ("existing", "new"):
        if alt == "existing" and camp_i is None:
            continue
        if alt == "existing":
            base = existing_base(camp_i, daily)
            size28 = max(float(cst.spend28[camp_i]), daily * 28.0)
            if not cst.live[camp_i]:
                notes.append("This campaign has not spent in the last 7 days, so its forecast leans on the pool.")
        else:
            base = new_base()
            size28 = daily * 28.0
        roas = base * math.exp(rhat) * _noise(report, cold, h, size28, rng)
        spend = np.full(DRAWS, spend_total)
        alts[alt] = {"baseline_roas": round(base, 3), "baseline_source":
                     ("the campaign's own Oracle forecast at this budget" if alt == "existing" else
                      f"the {POOL_LABEL[pool].lower()} pool's forecast x the new-campaign effect"),
                     **_summ(roas, spend, margin), "_roas": roas}
    chosen = alts["existing" if mode == "existing" else "new"]
    without = {k: v for k, v in chosen.items() if k != "_roas"}

    # ---- optimizations
    since = (p.days[-1] - pd.Timedelta(days=27)).date()
    if camp_i is not None:
        mix_ids = [cg.ids[camp_i]]
    else:
        mix_ids = [cg.ids[i] for i in np.flatnonzero(live)]
    levers = _levers(_breakdown(root, mix_ids, since), optimizations, b) if optimizations else []
    with_opt = None
    if any(lv.get("measured") for lv in levers):
        rev_m = np.ones(DRAWS)
        sp_m = np.ones(DRAWS)
        for lv in levers:
            if not lv.get("measured"):
                continue
            u = rng.uniform(0, 1, DRAWS)
            rev_m *= lv["low"]["revenue_mult"] + u * (lv["high"]["revenue_mult"] - lv["low"]["revenue_mult"])
            sp_m *= lv["low"]["spend_mult"] + u * (lv["high"]["spend_mult"] - lv["low"]["spend_mult"])
        sp = spend_total * sp_m
        with_opt = _summ(chosen["_roas"] * rev_m / sp_m, sp, margin)
    for a in alts.values():
        a.pop("_roas", None)

    # ---- how sure
    hk = ((cold or {}).get("holdout") or {}).get("knn") or {}
    ev_w = float(np.sum(w))
    if cold is None:
        grade, why = "Rough", "The new-creative check has not run yet, so the range uses wide default spreads."
    elif not (cold.get("verdict") or {}).get("rank_above_zero_both_splits"):
        grade, why = "Rough", ("In the backtest, similar past ads did not rank new ads steadily better than chance, "
                               "so this range leans on the campaign and is wide.")
    elif ev_w < 1.0:
        grade, why = "Rough", "Few past ads look like this one, so the forecast is mostly the campaign's own."
    else:
        grade, why = "Fair", (f"Built on {len(nb)} similar past ads. In the backtest these ranked new ads a little "
                              f"better than chance (rank correlation {hk.get('spearman_r') or 0:+.2f}).")
    words_c = (f"{round(hit_c * 10)} in 10 similar ads beat their campaign in their first 14 days."
               if hit_c is not None else "No similar ads to compare with yet.")
    words_b = (f"{round(hit_b * 10)} in 10 similar ads beat break-even in their first 14 days."
               if hit_b is not None else None)
    return {
        "ok": True, "as_of": p.days[-1].date().isoformat(), "start": s.isoformat(), "end": e.isoformat(), "days": h,
        "pool": pool, "pool_label": POOL_LABEL[pool],
        "creative": {"source": source, "files": scans, "ad_id": (ad_like or {}).get("ad_id") if source == "past_ad" else None,
                     "parts_used": [bk for bk, v in q.items() if v is not None]},
        "placement": {"mode": mode, "campaign_id": cg.ids[camp_i] if camp_i is not None else None,
                      "campaign_name": cg.names[camp_i] if camp_i is not None else None},
        "daily_budget": round(daily), "margin": round(margin, 4), "breakeven_roas": round(be, 2),
        "relative_effect": {"r": round(rhat, 4), "vs_campaign_pct": round((math.exp(rhat) - 1) * 100, 1),
                            "words": (f"Similar past ads did about {abs(math.exp(rhat) - 1) * 100:.0f}% "
                                      f"{'better' if rhat >= 0 else 'worse'} than their own campaign in their first 14 days, "
                                      "after shrinking toward an average ad.")},
        "forecast": without, "without_optimizations": without, "with_optimizations": with_opt,
        "optimizations": levers, "alternatives": alts,
        "existing_vs_new": {k: evn[k] for k in ("multiplier", "low", "high", "n_new", "n_existing", "used", "words")},
        "neighbours": neighbours,
        "hit_rate": {"similar_ads": int(len(nb)), "beat_campaign": round(hit_c, 3) if hit_c is not None else None,
                     "beat_campaign_words": words_c,
                     "beat_breakeven": round(hit_b, 3) if hit_b is not None else None,
                     "beat_breakeven_words": words_b},
        "how_sure": {"grade": grade, "why": why},
        "knn": knn, "notes": notes,
        "honest_limits": "Even Meta's own study of 100,000 ads explained about a fifth of new-ad results before launch. "
                         "Read this as a range and a hit rate, never a promise.",
    }


# ================================================================== 5. concepts (prospecting only)

def _plain(v: str) -> str:
    return str(v).replace("_", " ").strip()


def _ridge(X: np.ndarray, y: np.ndarray, w: np.ndarray, lam: float) -> np.ndarray:
    A = X.T @ (X * w[:, None]) + lam * np.eye(X.shape[1])
    return np.linalg.solve(A, X.T @ (w * y))


def element_effects(p: Panel, params: Params | None = None, pool: str = "prospecting",
                    half_life: float = 365.0) -> dict[str, Any]:
    """Relative effect of each creative element value inside one funnel pool: a weighted ridge regression of r (the
    ad vs its own campaign, first 14 days) on one-hot element values. Ridge shrinks thin values toward 0 and splits
    credit between elements that travel together. The strength is picked on the newest 30% of ads (fit on older)."""
    oc = outcomes(p)
    t = p.n_days - 1 - B.SETTLE_DAYS
    kn = known_asof(p, oc, t + 1, last=t)
    full = kn["age"] >= WINDOW
    m_pool = (oc.pool[kn["idx"]] == pool) & full
    idx = kn["idx"][m_pool]
    if len(idx) < 5:
        return {"ok": False, "pool": pool, "ads": int(len(idx)), "values": []}
    r, n, age = kn["r"][m_pool], kn["n"][m_pool], kn["age"][m_pool]
    g = p.grids["ad"]
    facts = {}
    if p.ad_facts is not None and not p.ad_facts.empty:
        facts = {str(x["ad_id"]): x for x in p.ad_facts.drop_duplicates("ad_id").to_dict("records")}
    cols: dict[str, int] = {}
    vals: list[list[str]] = []
    for i in idx:
        f = facts.get(g.ids[i], {})
        row = []
        for key, col, _ in ELEMENTS:
            v = _clean_val(f.get(col))
            if v is not None:
                row.append(f"{key}={v.lower()}")
        vals.append(row)
        for c in row:
            cols.setdefault(c, len(cols))
    X = np.zeros((len(idx), len(cols)))
    for a, row in enumerate(vals):
        for c in row:
            X[a, cols[c]] = 1.0
    wt = (n / (n + N_PRIOR)) * np.power(0.5, age / half_life)
    launch = oc.first[idx]
    o = np.argsort(launch, kind="stable")
    cut = int(len(o) * 0.7)
    tr, te = o[:cut], o[cut:]
    lam_grid = (1.0, 3.0, 10.0, 30.0, 100.0)
    cv: list[dict[str, Any]] = []
    best_lam, best_l = lam_grid[-1], float("inf")
    base_l = float(np.sum(wt[te] * r[te] ** 2) / max(wt[te].sum(), 1e-9)) if len(te) else float("nan")
    for lam in lam_grid:
        if not len(te) or not len(tr):
            break
        beta = _ridge(X[tr], r[tr], wt[tr], lam)
        loss = float(np.sum(wt[te] * (r[te] - X[te] @ beta) ** 2) / max(wt[te].sum(), 1e-9))
        cv.append({"strength": lam, "newer_ads_error": round(loss, 4)})
        if loss < best_l:
            best_lam, best_l = lam, loss
    beta = _ridge(X, r, wt, best_lam)
    count = X.sum(axis=0)
    out_vals = []
    inv = {j: c for c, j in cols.items()}
    for j in range(len(cols)):
        key, v = inv[j].split("=", 1)
        out_vals.append({"element": key, "value": v, "effect": float(beta[j]), "ads": int(count[j]),
                         "ad_ids": [g.ids[idx[a]] for a in np.flatnonzero(X[:, j])]})
    return {"ok": True, "pool": pool, "ads": int(len(idx)), "tagged_ads": int(sum(1 for v in vals if len(v) > 1)),
            "strength": best_lam, "cv": cv, "zero_error_newer_ads": round(base_l, 4) if base_l == base_l else None,
            "beats_zero_on_newer_ads": bool(best_l < base_l) if base_l == base_l else False,
            "values": out_vals, "_X": X, "_cols": cols, "_idx": idx, "_spend": kn["spend"][m_pool]}


def concepts_path(root: Path) -> Path:
    d = store.path(Path(root)).parent / "concepts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _concept_id(elements: dict[str, str]) -> str:
    return "c-" + hashlib.sha1(json.dumps(sorted(elements.items())).encode()).hexdigest()[:8]


_HOOK_WORDS = {"model_wearing": "a model wearing or using the product", "testimonial_review": "a real customer review",
               "text_question": "a question on screen", "product_closeup": "a close-up of the product",
               "hand_try_on": "a hand trying it on", "pov_creator": "a creator's point of view",
               "founder_or_maker": "the maker talking", "unboxing": "an unboxing", "catalogue_grid": "a grid of products",
               "comparison": "a side-by-side comparison"}


def _title(el: dict[str, str]) -> str:
    fmt = {"single_image": "Image", "video": "Video", "carousel": "Carousel"}.get(el.get("format", ""), "Ad")
    hook = _plain(el.get("hook", "")).capitalize() or "Fresh hook"
    angle = _plain(el.get("angle", ""))
    return f"{fmt}: {hook}, {angle} angle" if angle else f"{fmt}: {hook}"


def _idea(el: dict[str, str]) -> str:
    hook = _HOOK_WORDS.get(el.get("hook", ""), _plain(el.get("hook", "a strong opening")))
    bits = [f"Open with {hook}"]
    if el.get("angle"):
        bits.append(f"sell on {_plain(el['angle'])}")
    if el.get("talent") and el["talent"] != "none":
        bits.append(f"with {_plain(el['talent'])} on camera")
    if el.get("setting"):
        bits.append(f"in a {_plain(el['setting'])} setting")
    return ", ".join(bits) + "."


def concepts(root: Path | str, n: int = 8, *, panel: Panel | None = None, save: bool = True) -> dict[str, Any]:
    """Creative concepts for the PROSPECTING pool, ranked by predicted ROAS. Never retargeting: its high attributed
    ROAS comes from people who were about to buy (PRD 19, section 5)."""
    from core.oracle.train import current_params
    root = Path(root)
    p = panel or load(root)
    if p.is_empty() or "ad" not in p.grids:
        return {"ok": False, "reason": "No ad data yet.", "concepts": []}
    params, raw = current_params(root)
    report = store.load_report(root) or {}
    cold = load_coldstart(root)
    h_rec = float(((cold or {}).get("tuned") or {}).get("recency_half_life") or DEFAULT_KNN["recency_half_life"])
    pool = "prospecting"
    eff = element_effects(p, params, pool=pool, half_life=h_rec)
    t = p.n_days - 1
    last = p.days[-1].date()
    s, e = last + timedelta(days=1), last + timedelta(days=WINDOW)
    share = p.event_share(s, e)
    lifts = M.event_lift(p, t)
    base = M.pool_roas(p, t, params.pool_half_life, params.campaign.events > 0)[pool] * (
        1.0 + params.campaign.events * share * (lifts.get(pool, 1.0) - 1.0))
    out: dict[str, Any] = {"ok": True, "as_of": last.isoformat(), "pool": pool, "pool_label": POOL_LABEL[pool],
                           "pool_roas_next_14_days": round(base, 2),
                           "retargeting_note": "Concepts are for prospecting only. Retargeting ROAS looks high because "
                                               "it reaches people who were about to buy, so it is not a reason to make "
                                               "more retargeting ads.",
                           "concepts": [], "made_at": datetime.now().isoformat(timespec="seconds")}
    if not eff.get("ok"):
        out["reason"] = "Not enough prospecting ads with a full first 14 days yet."
        return out
    vals = eff["values"]
    by_el: dict[str, list[dict[str, Any]]] = {}
    for v in vals:
        if v["ads"] < 2:
            continue
        if v["element"] == "format" and v["value"] not in CONCEPT_FORMATS:
            continue
        by_el.setdefault(v["element"], []).append(v)
    for k in by_el:
        by_el[k].sort(key=lambda x: -x["effect"])
    core = [k for k in CONCEPT_CORE if by_el.get(k)]
    if not core:
        out["reason"] = "No creative labels on prospecting ads yet, so there is nothing to combine."
        return out
    X, cols, idx = eff["_X"], eff["_cols"], eff["_idx"]
    g = p.grids["ad"]
    spend = eff["_spend"]
    import itertools
    # per part: the values that did better than their campaign (up to 3), or the least bad one if none did
    tops = [[v for v in by_el[k] if v["effect"] > 0][:3] or by_el[k][:1] for k in core]
    cands = []
    for combo in itertools.product(*tops):
        el = {k: v["value"] for k, v in zip(core, combo)}
        score = float(sum(v["effect"] for v in combo))
        js = [cols[f"{k}={v}"] for k, v in el.items()]
        match = X[:, js].sum(axis=1)
        tried = int(np.sum(match == len(js)))
        cands.append((score, el, combo, tried, match))
    cands.sort(key=lambda x: -x[0])
    rng = np.random.default_rng(5)
    live = M.states(p, t, params)["campaign"]
    pm = live.live & np.array([q_ == pool for q_ in p.grids["campaign"].pool])
    typical28 = float(np.median(live.spend28[pm])) if pm.any() else 0.0
    noise = _noise(report, cold, WINDOW, typical28, rng)
    picked: list[dict[str, Any]] = []
    lbl_of = {a: c for a, _, c in ELEMENTS}
    # untried mixes first (tried fewer than 3 times); proven mixes only fill the list if there are too few
    for want_new in (True, False):
        for score, el, combo, tried, match in cands:
            if len(picked) >= n:
                break
            if (tried < 3) != want_new:
                continue
            if any(sum(el[k] == c["elements"].get(k) for k in el) > len(el) - 2 for c in picked):
                continue
            extra = {}
            if el.get("format") == "video" and by_el.get("length"):
                best_len = next((v for v in by_el["length"] if v["value"] not in ("static",)), None)
                if best_len:
                    extra["length"] = best_len["value"]
                    score += best_len["effect"]
            roas = base * math.exp(score) * noise
            q = np.quantile(roas, [0.1, 0.5, 0.9])
            ev_idx = np.argsort(-(match * 1e12 + spend), kind="stable")[:6]
            ev = [g.ids[idx[a]] for a in ev_idx if match[a] >= 2]
            why = []
            for k, v in sorted(zip(core, combo), key=lambda kv: -abs(kv[1]["effect"]))[:3]:
                pct = (math.exp(v["effect"]) - 1) * 100
                why.append(f"{lbl_of[k]} '{_plain(v['value'])}': ads with it did about {abs(pct):.0f}% "
                           f"{'better' if pct >= 0 else 'worse'} than their campaign ({v['ads']} ads).")
            min_n = min(v["ads"] for v in combo)
            if not eff["beats_zero_on_newer_ads"]:
                sure = "Low: on the newest ads, these element effects did not predict better than 'an average ad'."
            elif not want_new:
                sure = f"Fair: this exact mix has already run in {tried} ads. Make fresh versions of it."
            elif min_n >= 10:
                sure = f"Fair: each part has been tried in {min_n}+ ads, but this mix has been tried {tried} times."
            else:
                sure = f"Low: one part has only {min_n} ads behind it, and this mix has been tried {tried} times."
            elements = {**el, **extra}
            picked.append({"id": _concept_id(elements), "title": _title(elements), "idea": _idea(elements),
                           "elements": elements, "pool": pool, "mix": "untried" if want_new else "proven",
                           "relative_effect_pct": round((math.exp(score) - 1) * 100, 1),
                           "roas": {"p10": round(float(q[0]), 2), "p50": round(float(q[1]), 2),
                                    "p90": round(float(q[2]), 2)},
                           "tried": tried, "evidence_ad_ids": ev, "why": why, "how_sure": sure})
    picked.sort(key=lambda c: -c["roas"]["p50"])
    out["concepts"] = picked
    out["elements"] = [{k: v[k] for k in ("element", "value", "effect", "ads")} | {"effect_pct": round((math.exp(v["effect"]) - 1) * 100, 1)}
                       for v in sorted(vals, key=lambda x: -x["effect"]) if v["ads"] >= 2]
    out["model"] = {"ads": eff["ads"], "tagged_ads": eff["tagged_ads"], "strength": eff["strength"], "cv": eff["cv"],
                    "beats_zero_on_newer_ads": eff["beats_zero_on_newer_ads"],
                    "how": "Each element's effect is how much better or worse ads with it did than their own campaign "
                           "in their first 14 days, inside prospecting only, shrunk toward zero. A concept adds up its "
                           "parts and is kept only if that exact mix has been tried fewer than 3 times."}
    if save:
        (concepts_path(root) / "concepts.json").write_text(json.dumps(out, default=_json_default), encoding="utf-8")
    return out


# ================================================================== 6. generate a script, a sample image or a UGC job

def _find_concept(root: Path, concept_id: str) -> dict[str, Any] | None:
    f = concepts_path(root) / "concepts.json"
    if f.is_file():
        try:
            for c in json.loads(f.read_text(encoding="utf-8")).get("concepts") or []:
                if c.get("id") == concept_id:
                    return c
        except (OSError, ValueError):
            pass
    for c in concepts(root, n=30, save=False).get("concepts") or []:
        if c.get("id") == concept_id:
            return c
    return None


SCRIPT_SCHEMA = """{"title": "short working title", "hook": "the first line, said or shown in the first 2 seconds",
"beats": [{"beat": "Hook", "say": "spoken line", "show": "what the camera shows"},
          {"beat": "Setup", "say": "...", "show": "..."}, {"beat": "Demo", "say": "...", "show": "..."},
          {"beat": "Turn", "say": "...", "show": "..."}, {"beat": "CTA", "say": "...", "show": "..."}],
"cta": "the closing call to action", "on_screen_text": ["short caption", "short caption"]}"""


def _template_script(c: dict[str, Any]) -> dict[str, Any]:
    el = c.get("elements") or {}
    hook = _HOOK_WORDS.get(el.get("hook", ""), "the piece up close")
    angle = _plain(el.get("angle", "everyday wear"))
    talent = _plain(el.get("talent", "creator")) if el.get("talent") not in (None, "none") else "hands only"
    setting = _plain(el.get("setting", "home indoor"))
    beats = [
        {"beat": "Hook", "say": "Okay, I have to show you this.", "show": f"Open on {hook}, {setting}, first second."},
        {"beat": "Setup", "say": "I wanted something I would actually use every day.",
         "show": f"{talent.capitalize()} in natural light, casual framing."},
        {"beat": "Demo", "say": "Here is how it looks in real life.", "show": "Slow turn, close-up of the product detail."},
        {"beat": "Turn", "say": "It is simple, and that is the point.", "show": f"Back to the full look, {angle} feel."},
        {"beat": "CTA", "say": "Have a look on the site.", "show": "Product shot with the brand name."},
    ]
    return {"title": c.get("title") or "Concept script", "hook": beats[0]["say"], "beats": beats,
            "cta": beats[-1]["say"], "on_screen_text": [c.get("idea", "")[:60]]}


def _script_md(s: dict[str, Any], c: dict[str, Any], source: str) -> str:
    lines = [f"# {s.get('title') or c.get('title')}", "", f"Concept: {c.get('idea', '')}", "",
             f"Hook: {s.get('hook', '')}", ""]
    for b in s.get("beats") or []:
        lines += [f"## {b.get('beat', '')}", f"Say: {b.get('say', '')}", f"Show: {b.get('show', '')}", ""]
    lines += [f"CTA: {s.get('cta', '')}", "", "Written by: " + ("AI, checked against the Brand Brain" if source == "ai"
                                                               else "the fact-free template (AI was not used)")]
    return "\n".join(lines).replace("\u2014", ", ") + "\n"


def _write(path: Path, data: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data, indent=1, ensure_ascii=False, default=_json_default)
    path.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
    return path.as_posix()


def _rel(root: Path, f: str | Path) -> str:
    try:
        return Path(f).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(f).as_posix()


def _has_key(root: Path, names: tuple[str, ...]) -> bool:
    """Is any of these keys set for this brand? Only a yes or no; the value is never read out."""
    from core import env_util
    env = env_util.load_env(root)
    return any(bool(str(env.get(k) or "").strip()) for k in names)


def _script(root: Path, c: dict[str, Any], writer=None, checker=None) -> tuple[dict[str, Any], str, list[str]]:
    from core.engine import ai_writer, brand_brain, creative_desk
    notes: list[str] = []
    if writer is not None or ai_writer.ai_on():
        try:
            ctx = brand_brain.compile_context(root, "video")
            prod = creative_desk._pick_product(ctx, None)
            facts, offer_ok = creative_desk._creative_facts(ctx, prod)
            voice, bw, bc = creative_desk._creative_voice(ctx)
            el = c.get("elements") or {}
            brief = (f"Write a short UGC-style video ad script (20 to 30 seconds) for a prospecting audience who do not "
                     f"know the brand yet. Concept: {c.get('idea')}. Creative parts: "
                     + ", ".join(f"{k} = {_plain(v)}" for k, v in el.items())
                     + ". Use exactly 5 beats in this order: Hook, Setup, Demo, Turn (an honest underclaim), CTA "
                       "(soft). Spoken lines sound like a real person, short sentences.")
            res = ai_writer.write_checked(root, job="UGC video ad script", brief=brief, facts=facts, voice=voice,
                                          schema=SCRIPT_SCHEMA, offer_ok=offer_ok, banned_words=bw, banned_claims=bc,
                                          writer=writer, checker=checker, max_tokens=3000)
            if res.get("ok") and isinstance(res.get("data"), dict) and res["data"].get("beats"):
                notes += ai_writer.drop_open(res["data"], res.get("open_issues") or [])
                return res["data"], "ai", notes
            notes.append(f"AI did not give a usable script ({res.get('error') or 'empty reply'}), so the template "
                         "was used.")
        except Exception as e:  # never fail the button: fall back to the template
            notes.append(f"AI writing failed ({type(e).__name__}), so the template was used.")
    else:
        notes.append("AI writing is off on this computer, so the fact-free template was used. Edit it before use.")
    return _template_script(c), "template", notes


def generate(root: Path | str, concept_id: str, kind: str, *, writer=None, checker=None) -> dict[str, Any]:
    """kind 'script' | 'image' | 'ugc'. Files go to outputs/oracle/concepts/<concept_id>/. Nothing is published,
    launched or spent: a video job is only saved in the Creative desk for the owner to render."""
    root = Path(root)
    kind = str(kind or "").strip().lower()
    if kind not in ("script", "image", "ugc"):
        raise ValueError("kind must be script, image or ugc")
    if not re.fullmatch(r"c-[0-9a-f]{8}", str(concept_id or "")):
        raise ValueError("unknown concept id")
    c = _find_concept(root, concept_id)
    if c is None:
        return {"ok": False, "concept_id": concept_id, "reason": "That concept is no longer in the list. Refresh it."}
    d = concepts_path(root) / concept_id
    d.mkdir(parents=True, exist_ok=True)
    _write(d / "concept.json", c)
    from core.engine import ai_writer
    if kind == "script":
        s, source, notes = _script(root, c, writer, checker)
        paths = [_write(d / "script.json", {"concept_id": concept_id, "source": source, "script": s, "notes": notes,
                                            "made_at": datetime.now().isoformat(timespec="seconds")}),
                 _write(d / "script.md", _script_md(s, c, source))]
        return {"ok": True, "kind": kind, "concept_id": concept_id, "source": source, "script": s, "notes": notes,
                "paths": [_rel(root, x) for x in paths]}
    if kind == "image":
        from core.engine import brand_brain
        el = c.get("elements") or {}
        try:
            brand = brand_brain.compile_context(root, "static").get("brand_name") or "the brand"
        except Exception:
            brand = "the brand"
        aspect = "4:5"
        prompt = (f"Paid social ad photo for {brand}. {c.get('idea', '')} "
                  f"Shot: {_plain(el.get('shoot_style') or el.get('shot') or 'natural light, real skin texture')}. "
                  f"Setting: {_plain(el.get('setting', 'home indoor'))}. The product is sharp and clearly visible, "
                  "true to colour, no invented logos, no text on the image. Aspect ratio 4:5, mobile feed.")
        paths = [_write(d / "image_prompt.json", {"concept_id": concept_id, "prompt": prompt, "aspect_ratio": aspect,
                                                  "made_at": datetime.now().isoformat(timespec="seconds")})]
        if not ai_writer.ai_on() or not _has_key(root, IMAGE_KEYS):
            return {"ok": True, "kind": kind, "concept_id": concept_id, "status": "prompt_only", "prompt": prompt,
                    "paths": [_rel(root, x) for x in paths],
                    "note": "No image key is set (or AI is off), so the prompt is saved for you to use. Add a Gemini "
                            "or OpenAI key to render it here."}
        from core.engine import creative_desk
        state = creative_desk._load_static_state(root)
        item_id = f"st_oracle_{concept_id[2:]}_{datetime.now().strftime('%H%M%S')}"
        state["items"].append({"id": item_id, "mode": "static_sprint", "source": "oracle_concept",
                               "concept_id": concept_id, "aspect_ratio": aspect, "headline": c.get("title"),
                               "angle": _plain(el.get("angle", "")), "colors": [], "layout_type": "photo",
                               "prompt_nano_banana": prompt, "prompt_gpt_image": prompt, "copy_source": "template",
                               "render_status": "prompt_ready", "sent_to_launch": False,
                               "created_at": datetime.now().isoformat(timespec="seconds")})
        creative_desk._save_static_state(root, state)
        r = creative_desk.render_static_asset(root, item_id)
        if r.get("ok") and r.get("path"):
            src = creative_desk._desk_dir(root) / r["path"]
            if src.is_file():
                dst = d / "sample_image.png"
                dst.write_bytes(src.read_bytes())
                paths.append(dst.as_posix())
            return {"ok": True, "kind": kind, "concept_id": concept_id, "status": "rendered", "prompt": prompt,
                    "provider": r.get("provider"), "creative_desk_item": item_id,
                    "paths": [_rel(root, x) for x in paths]}
        return {"ok": True, "kind": kind, "concept_id": concept_id, "status": r.get("status") or "prompt_only",
                "prompt": prompt, "creative_desk_item": item_id, "paths": [_rel(root, x) for x in paths],
                "note": f"The image did not render ({r.get('error') or r.get('reason') or 'no image came back'}). "
                        "The prompt is saved."}
    # ---- ugc: a draft video job in the Creative desk, never rendered here
    sf = d / "script.json"
    script, source, notes = None, "template", []
    if sf.is_file():
        try:
            j = json.loads(sf.read_text(encoding="utf-8"))
            script, source = j.get("script"), j.get("source") or "template"
        except (OSError, ValueError):
            script = None
    if not isinstance(script, dict):
        script, source, notes = _script(root, c, writer, checker)
        _write(sf, {"concept_id": concept_id, "source": source, "script": script, "notes": notes,
                    "made_at": datetime.now().isoformat(timespec="seconds")})
    spoken = " ".join(str(b.get("say") or "").strip().rstrip(".") + "." for b in script.get("beats") or [] if b.get("say"))
    from core.engine import creative_desk
    proj = creative_desk.create_video_project(root, source_mode="paste", title=str(script.get("title") or c["title"])[:80],
                                              duration_sec=30, style="ugc", raw_script=spoken, use_ai=False)
    has_video = _has_key(root, VIDEO_KEYS)
    status = "ready_to_render" if has_video else "draft"
    job = {"concept_id": concept_id, "video_project_id": proj.get("id"), "status": status, "style": "ugc",
           "script_source": source, "spoken": spoken, "made_at": datetime.now().isoformat(timespec="seconds"),
           "note": ("Saved in the Creative desk. Open it there and press Render when you are ready; nothing was "
                    "rendered, published or spent." if has_video else
                    "No video provider key is set, so the job is saved as a draft in the Creative desk. Nothing was "
                    "rendered, published or spent.")}
    paths = [_write(d / "ugc_job.json", job), sf.as_posix()]
    return {"ok": True, "kind": kind, "concept_id": concept_id, "status": status, "video_project_id": proj.get("id"),
            "script_source": source, "notes": notes, "note": job["note"], "paths": [_rel(root, x) for x in paths]}
