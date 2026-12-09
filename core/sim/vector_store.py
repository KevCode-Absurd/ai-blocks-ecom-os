"""Dual-Space Creative Vector Store & Trajectory Engine (PRD 13).

Builds and persists two coupled vector spaces for every ad, ad set, and campaign in a brand's warehouse up to an
explicit `cutoff_date` (default: latest date in `meta_daily_insights`):

1. Semantic / Creative Space (`v_sem`):
   Visual tags (`ad_elements`), copy (`meta_creatives`), script beats (`outputs/creative-intel/similarity/index.json`),
   and targeting context (`adset_audiences`) encoded with `gemini-embedding-001` (768-d, disk-cached via
   `core.knowledge.embed.Embedder`; deterministic hashed TF-IDF fallback when `ECOMOS_AI_OFF=1` or offline)
   concatenated with standardized structured creative/targeting features.

2. Performance / Behavioral Space (`v_perf`):
   Lifecycle ROAS vs account baseline, gross-profit efficiency vs break-even, Week 1 -> Week 2 -> Weeks 3-4 ->
   Mature retention ratios, fitted fatigue decay slope `decay_lambda`, budget-scaling elasticity `elasticity_b`
   (enriched by `meta_activity_log` budget edits), CTR/CVR/AOV ratios, frequency slope, and spend scale.

3. Joint Space (`v_joint`) + Pure-NumPy SVD 3D/2D projection + Bottom-up Ad -> Ad Set -> Campaign centroid roll-up.

Reads `warehouse.duckdb` strictly read-only and persists queryable vector tables in `outputs/sim_v2/vectors.duckdb`
plus fast NumPy/JSON caches in `outputs/sim_v2/` so concurrent console reads never collide on Windows file locks.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from core.knowledge.embed import Embedder
from core.memory.warehouse import connect as wh_connect, open_db

SEM_WEIGHT_EMBED = 0.75
SEM_WEIGHT_STRUCT = 0.25
JOINT_WEIGHT_SEM = 0.55
JOINT_WEIGHT_PERF = 0.45
FALLBACK_HASH_DIM = 128
STRUCT_CAT_TOP_K = 12
LIVE_LOOKBACK_DAYS = 14  # trailing window for stable ROAS/spend anchor; is_live strictly requires spend > 0 on cutoff_date
STORE_SCHEMA_VERSION = "v2.1"

BUCKETS = {
    "evergreen_scaler": {
        "label": "Evergreen scaler",
        "desc": "Profitable past 14 days with minimal ROAS decay.",
    },
    "fast_burner": {
        "label": "Fast burner",
        "desc": "Strong early ROAS that tapers sharply with age or frequency.",
    },
    "steady_core": {
        "label": "Steady core",
        "desc": "Near or above break-even with consistent delivery.",
    },
    "sub_breakeven": {
        "label": "Below break-even",
        "desc": "Consistently under break-even ROAS after meaningful spend.",
    },
    "early_signal": {
        "label": "Early signal",
        "desc": "Too few active days to separate signal from noise; leans on lookalikes.",
    },
}

_TRAJ_KEYS = ("age", "date", "spend", "revenue", "roas", "freq", "promo")


def _pack_points(pts: Any) -> np.ndarray | None:
    """One ad's points as a (n, 7) float array, or None when any point would not come back exactly the same."""
    if not isinstance(pts, list):
        return None
    rows = []
    for p in pts:
        if not isinstance(p, dict) or tuple(p) != _TRAJ_KEYS:
            return None
        age, d, promo = p["age"], p["date"], p["promo"]
        nums = (p["spend"], p["revenue"], p["roas"], p["freq"])
        if type(age) is not int or type(promo) is not bool or any(type(v) is not float for v in nums):
            return None
        try:
            o = date.fromisoformat(d).toordinal() if type(d) is str else None
        except ValueError:
            o = None
        if o is None or date.fromordinal(o).isoformat() != d or abs(age) >= 2 ** 52:
            return None
        rows.append((float(age), float(o), *nums, 1.0 if promo else 0.0))
    return np.array(rows, dtype=np.float64).reshape(len(rows), 7)


class _Trajectories(Mapping):
    """ad id -> its daily points, kept as one small float array per ad instead of up to 60 dicts. Every read gives
    a new list of the same dicts (same keys, order, types and values) the JSON store holds."""

    def __init__(self, raw: dict[str, Any]):
        self._d: dict[str, Any] = {}
        for aid, pts in raw.items():
            arr = _pack_points(pts)
            self._d[aid] = pts if arr is None else arr

    def __getitem__(self, aid: str) -> list[dict[str, Any]]:
        v = self._d[aid]
        if not isinstance(v, np.ndarray):
            return v
        return [{"age": int(r[0]), "date": date.fromordinal(int(r[1])).isoformat(), "spend": float(r[2]),
                 "revenue": float(r[3]), "roas": float(r[4]), "freq": float(r[5]), "promo": bool(r[6])}
                for r in v.tolist()]

    def __iter__(self):
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)


# (brand folder, cutoff) -> (warehouse sig, AI modes it answers, store). Only the newest warehouse sig is kept, and a
# few cutoffs per brand. A store answers "off" always; it answers "on" too when it was built with the API allowed or
# holds Gemini vectors (the same rule the disk cache below follows), so the two never keep two copies of one store.
_MEM_CACHE: dict[tuple[str, str], tuple[str, frozenset, dict[str, Any]]] = {}
_MEM_LOCK = threading.Lock()
_MEM_PER_BRAND = 4


def _mem_get(root_s: str, cutoff: str, sig: str, ai_flag: str) -> dict[str, Any] | None:
    with _MEM_LOCK:
        hit = _MEM_CACHE.get((root_s, cutoff))
    if hit is not None and hit[0] == sig and ai_flag in hit[1]:
        return hit[2]
    return None


def _mem_put(root_s: str, cutoff: str, sig: str, ai_flag: str, store: dict[str, Any]) -> None:
    gemini = (store.get("meta") or {}).get("embedding_mode") == "gemini"
    modes = frozenset(("off", "on")) if (ai_flag == "on" or gemini) else frozenset(("off",))
    with _MEM_LOCK:
        for k in [k for k, v in _MEM_CACHE.items() if k[0] == root_s and (v[0] != sig or k[1] == cutoff)]:
            _MEM_CACHE.pop(k, None)
        _MEM_CACHE[(root_s, cutoff)] = (sig, modes, store)
        mine = [k for k in _MEM_CACHE if k[0] == root_s]
        for k in mine[:max(0, len(mine) - _MEM_PER_BRAND)]:
            _MEM_CACHE.pop(k, None)


# ---------------------------------------------------------------- helpers

def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _clean_str(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "null", "nat") else s


def _l2_rows(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float64)
    if m.ndim == 1:
        n = float(np.linalg.norm(m))
        return m / n if n > 1e-12 else m
    n = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(n > 1e-12, n, 1.0)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9%]+", text.lower())


def _hash_tfidf_encode(texts: list[str], dim: int = FALLBACK_HASH_DIM,
                       idf: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic offline text vectorization via signed feature hashing + IDF."""
    n = len(texts)
    tf = np.zeros((n, dim), dtype=np.float64)
    df = np.zeros(dim, dtype=np.float64)
    for i, t in enumerate(texts):
        toks = _tokens(t)
        if not toks:
            continue
        seen = set()
        # unigrams + bigrams for richer semantic separation offline
        grams = toks + [f"{toks[k]}_{toks[k + 1]}" for k in range(len(toks) - 1)]
        for g in grams:
            h = int(hashlib.blake2b(g.encode("utf-8"), digest_size=4).hexdigest(), 16)
            col = h % dim
            sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
            tf[i, col] += sign
            seen.add(col)
        for col in seen:
            df[col] += 1.0
    if idf is None:
        idf = np.log((1.0 + n) / (1.0 + df)) + 1.0
    mat = tf * idf[None, :]
    return _l2_rows(mat), idf


def _video_band(sec: float) -> str:
    if sec <= 0:
        return "static"
    if sec < 10:
        return "under_10s"
    if sec < 18:
        return "10_18s"
    if sec < 30:
        return "18_30s"
    if sec < 45:
        return "30_45s"
    return "45s_plus"


def _breakeven_roas(root: Path) -> float:
    try:
        from core.sim.run import breakeven
        be = float(breakeven(root))
        if math.isfinite(be) and be > 0:
            return be
    except (Exception, SystemExit):
        pass
    return 2.5


def _table_exists(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    try:
        r = con.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE lower(table_name) = lower(?)",
            [name],
        ).fetchone()
        return bool(r and r[0] > 0)
    except Exception:
        return False


def _table_cols(con: duckdb.DuckDBPyConnection, name: str) -> set[str]:
    if not _table_exists(con, name):
        return set()
    try:
        return {str(r[0]).lower() for r in con.execute(f'DESCRIBE "{name}"').fetchall()}
    except Exception:
        return set()


# The columns the build reads from each metadata table (the rest of a wide table is never looked at).
_CREATIVE_COLS = ("ad_id", "ad_name", "campaign_id", "campaign_name", "cta", "format", "headline", "image_url",
                  "primary_text", "thumbnail_url", "video_lengths_s")
_ELEMENT_COLS = ("ad_id", "cta_button", "el_angle", "el_aspect_ratio", "el_brand_fit_score", "el_hook_type", "el_offer_type",
                 "el_product_clarity_score", "el_thumb_stop_score", "el_v2_product_scale", "el_v2_setting",
                 "el_v2_shoot_style", "el_v2_shot_type", "el_v2_styling", "el_v2_talent_gender", "el_v2_text_overlay_type",
                 "format", "video_lengths_s")
_AUDIENCE_COLS = ("adset_id", "adset_name", "age_range", "audience_type", "campaign_id", "campaign_name", "funnel_stage",
                  "gender_target", "placements")


def _used_rows(con: duckdb.DuckDBPyConnection, table: str, want: tuple[str, ...]) -> list[dict[str, Any]]:
    """SELECT * FROM table as records, holding only the columns in `want` (a missing one reads as None either way)."""
    have = [str(r[0]) for r in con.execute(f'DESCRIBE "{table}"').fetchall()]
    cols = [c for c in have if c in want]
    if not cols:
        return []
    sel = ", ".join('"' + c.replace('"', '""') + '"' for c in cols)
    return con.execute(f"SELECT {sel} FROM {table}").fetchdf().to_dict("records")


def _max_warehouse_date(con: duckdb.DuckDBPyConnection) -> str:
    r = con.execute("SELECT MAX(date) FROM meta_daily_insights WHERE spend > 0").fetchone()
    if r and r[0] is not None:
        return str(r[0])[:10]
    r2 = con.execute("SELECT MAX(date) FROM meta_daily_insights").fetchone()
    if r2 and r2[0] is not None:
        return str(r2[0])[:10]
    return date.today().isoformat()


def _fit_svd_3d(X: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    """Pure NumPy SVD/PCA projection to 3D in [-1, 1] plus deterministic basis for live query projection."""
    n, d = X.shape
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64), {
            "mean": [0.0] * d, "components": [[0.0] * d for _ in range(3)],
            "scale": [1.0, 1.0, 1.0], "explained": [0.0, 0.0, 0.0],
        }
    mean = X.mean(axis=0)
    xc = X - mean
    if n == 1:
        comps = np.zeros((3, d), dtype=np.float64)
        for k in range(min(3, d)):
            comps[k, k] = 1.0
        return np.zeros((1, 3), dtype=np.float64), {
            "mean": mean.tolist(), "components": comps.tolist(),
            "scale": [1.0, 1.0, 1.0], "explained": [1.0, 0.0, 0.0],
        }
    # Economy SVD
    U, S, Vt = np.linalg.svd(xc, full_matrices=False)
    k_avail = min(3, Vt.shape[0])
    comps = np.zeros((3, d), dtype=np.float64)
    comps[:k_avail] = Vt[:k_avail]
    # Deterministic sign convention: largest magnitude element in each component is positive
    for k in range(k_avail):
        idx = int(np.argmax(np.abs(comps[k])))
        if comps[k, idx] < 0:
            comps[k] = -comps[k]
    coords = xc @ comps.T
    # Robust scaling using 98th percentile so outliers do not crush the cluster
    scales = []
    for k in range(3):
        p98 = float(np.percentile(np.abs(coords[:, k]), 98)) if n > 4 else float(np.max(np.abs(coords[:, k])))
        sc = p98 if p98 > 1e-6 else 1.0
        scales.append(sc)
        coords[:, k] = np.clip(coords[:, k] / sc, -1.25, 1.25)
    tot_var = float(np.sum(S ** 2))
    explained = [round(float(S[k] ** 2 / tot_var), 4) if (k < len(S) and tot_var > 1e-12) else 0.0 for k in range(3)]
    return coords, {
        "mean": mean.tolist(),
        "components": comps.tolist(),
        "scale": scales,
        "explained": explained,
    }


def project_with_basis(vec: np.ndarray, basis: dict[str, Any]) -> list[float]:
    """Project a single vector onto a saved 3D SVD basis."""
    mean = np.asarray(basis["mean"], dtype=np.float64)
    comps = np.asarray(basis["components"], dtype=np.float64)
    scales = np.asarray(basis["scale"], dtype=np.float64)
    v = np.asarray(vec, dtype=np.float64)
    if v.shape[0] != mean.shape[0]:
        return [0.0, 0.0, 0.0]
    raw = (v - mean) @ comps.T
    scaled = np.clip(raw / np.where(scales > 1e-6, scales, 1.0), -1.25, 1.25)
    return [round(float(x), 4) for x in scaled]


def _fit_decay_and_elasticity(
    days_df: pd.DataFrame,
    budget_event_dates: set[str],
    pooled_b: float,
) -> tuple[float, float, float, dict[str, float | None]]:
    """Compute empirical fatigue decay slope, spend elasticity, frequency slope, and age-bucket ROAS."""
    n = len(days_df)
    if n == 0:
        return 0.008, pooled_b, 0.0, {"w1": None, "w2": None, "w34": None, "mature": None}

    spend = days_df["spend"].to_numpy(dtype=np.float64)
    rev = days_df["purchase_value"].to_numpy(dtype=np.float64)
    freq = days_df["frequency"].to_numpy(dtype=np.float64)
    promo = days_df["is_promo_day"].to_numpy(dtype=bool) if "is_promo_day" in days_df else np.zeros(n, dtype=bool)
    age = np.arange(1, n + 1, dtype=np.float64)

    def _bucket_roas(lo: int, hi: int | None) -> float | None:
        m = (age >= lo) & ((age <= hi) if hi is not None else True)
        sp = float(spend[m].sum())
        if sp <= 0:
            return None
        return float(rev[m].sum()) / sp

    buckets = {
        "w1": _bucket_roas(1, 7),
        "w2": _bucket_roas(8, 14),
        "w34": _bucket_roas(15, 30),
        "mature": _bucket_roas(31, None),
    }

    # 1) Decay slope lambda: positive => ROAS drops with age_day; fitted on rolling 5-day non-promo ROAS
    decay_lambda = 0.005  # gentle default prior
    non_promo = ~promo
    if n >= 6:
        # Smooth with 5-day rolling sum to tame lumpy high-AOV orders
        s5 = pd.Series(spend).rolling(5, min_periods=2).sum().to_numpy()
        r5 = pd.Series(rev).rolling(5, min_periods=2).sum().to_numpy()
        valid = non_promo & (s5 > 0) & (r5 > 0)
        if valid.sum() >= 4:
            x = age[valid]
            y = np.log(r5[valid] / s5[valid])
            w = np.sqrt(np.maximum(s5[valid], 1.0))
            wx = float(np.sum(w * x) / np.sum(w))
            wy = float(np.sum(w * y) / np.sum(w))
            dx = x - wx
            den = float(np.sum(w * dx * dx))
            if den > 1e-6:
                slope = float(np.sum(w * dx * (y - wy)) / den)
                raw_lam = float(np.clip(-slope, -0.015, 0.045))
                shrink = n / (n + 20.0)
                decay_lambda = shrink * raw_lam + (1.0 - shrink) * 0.005

    # 2) Budget elasticity b: fitted on 7-day rolling windows (matching curves.py to avoid 1-day lumpy attenuation)
    elasticity_b = pooled_b
    if n >= 10:
        s7 = pd.Series(spend).rolling(7, min_periods=4).mean().to_numpy()
        r7 = pd.Series(rev).rolling(7, min_periods=4).mean().to_numpy()
        valid_e = non_promo & (s7 > 0) & (r7 > 0)
        if valid_e.sum() >= 6:
            sp_v = s7[valid_e]
            spread = float(np.percentile(sp_v, 90) / max(np.percentile(sp_v, 10), 1e-6))
            if spread >= 1.35:
                lx = np.log(sp_v)
                ly = np.log(r7[valid_e])
                dates_v = days_df["date_str"].to_numpy()[valid_e]
                w_e = np.array([2.0 if d in budget_event_dates else 1.0 for d in dates_v], dtype=np.float64)
                mx = float(np.sum(w_e * lx) / np.sum(w_e))
                my = float(np.sum(w_e * ly) / np.sum(w_e))
                dx = lx - mx
                den = float(np.sum(w_e * dx * dx))
                if den > 1e-6:
                    b_own = float(np.clip(np.sum(w_e * dx * (ly - my)) / den, 0.55, 1.0))
                    w_b = n / (n + 35.0)
                    elasticity_b = float(np.clip(w_b * b_own + (1.0 - w_b) * pooled_b, 0.55, 1.0))

    # 3) Frequency slope (frequency rise per 7 active days)
    freq_slope = 0.0
    vf = freq > 0
    if vf.sum() >= 4:
        xf = age[vf] / 7.0
        yf = freq[vf]
        dx = xf - xf.mean()
        den = float(np.sum(dx * dx))
        if den > 1e-6:
            freq_slope = float(np.clip(np.sum(dx * (yf - yf.mean())) / den, -0.5, 2.5))

    return float(decay_lambda), float(elasticity_b), float(freq_slope), buckets


def _classify_bucket(
    active_days: int,
    spend: float,
    roas: float,
    be: float,
    decay_lambda: float,
    age_buckets: dict[str, float | None],
    min_meaningful_spend: float,
) -> str:
    if active_days < 7 or spend < min_meaningful_spend:
        return "early_signal"
    w1 = age_buckets.get("w1")
    w34 = age_buckets.get("w34") or age_buckets.get("w2")
    if roas >= be and active_days >= 14 and decay_lambda <= 0.014:
        return "evergreen_scaler"
    if (w1 is not None and w1 >= be) and (
        decay_lambda > 0.015 or (w34 is not None and w1 > 0 and w34 < 0.72 * w1)
    ):
        return "fast_burner"
    if roas >= 0.85 * be:
        return "steady_core"
    return "sub_breakeven"


def _build_semantic_text(rec: dict[str, Any]) -> str:
    parts = []
    for k, label in (
        ("format", "format"),
        ("funnel_stage", "funnel"),
        ("audience_type", "audience"),
        ("gender_target", "gender"),
        ("age_range", "age"),
        ("placements", "placements"),
        ("el_angle", "angle"),
        ("el_aspect_ratio", "aspect"),
        ("el_v2_shoot_style", "shoot_style"),
        ("el_v2_shot_type", "shot_type"),
        ("el_v2_setting", "setting"),
        ("el_v2_styling", "styling"),
        ("el_v2_product_scale", "product_scale"),
        ("el_v2_talent_gender", "talent"),
        ("el_v2_text_overlay_type", "text_overlay"),
        ("el_hook_type", "hook_type"),
        ("el_offer_type", "offer"),
        ("el_summary", "summary"),
        ("el_hook_note", "hook"),
        ("el_transcript", "transcript"),
        ("beats", "beats"),
        ("headline", "headline"),
        ("primary_text", "copy"),
        ("cta", "cta"),
        ("ad_name", "ad"),
        ("campaign_name", "campaign"),
    ):
        v = _clean_str(rec.get(k))
        if v:
            parts.append(f"{label}: {v[:360]}")
    return " | ".join(parts) or _clean_str(rec.get("ad_name")) or _clean_str(rec.get("entity_id"))


def _encode_struct_vocab(records: list[dict[str, Any]]) -> dict[str, list[str]]:
    fields = [
        "format", "funnel_stage", "audience_type", "gender_target", "el_aspect_ratio",
        "el_angle", "el_v2_shoot_style", "el_v2_shot_type", "el_v2_setting",
        "el_v2_text_overlay_type", "video_band",
    ]
    vocab: dict[str, list[str]] = {}
    for f in fields:
        counts: dict[str, int] = {}
        for r in records:
            v = _clean_str(r.get(f)).lower()
            if v:
                counts[v] = counts.get(v, 0) + 1
        top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:STRUCT_CAT_TOP_K]
        vocab[f] = [k for k, _ in top]
    return vocab


def encode_struct_row(rec: dict[str, Any], vocab: dict[str, list[str]]) -> np.ndarray:
    vals: list[float] = []
    for f, cats in vocab.items():
        v = _clean_str(rec.get(f)).lower()
        for c in cats:
            vals.append(1.0 if v == c else 0.0)
    # Append 3 normalized creative quality scores when available (default neutral 0.5)
    for sf in ("thumb_stop_score", "product_clarity_score", "brand_fit_score"):
        raw = _safe_float(rec.get(sf), 5.0)
        vals.append(float(np.clip(raw / 10.0, 0.0, 1.0)))
    return _l2_rows(np.asarray(vals, dtype=np.float64))


def encode_semantic_query(
    root: Path,
    text: str,
    attrs: dict[str, Any],
    basis: dict[str, Any],
    *,
    allow_api: bool = True,
) -> np.ndarray:
    """Encode a brand-new creative or proposed campaign into the exact frozen `v_sem` space."""
    emb_mode = basis.get("embedding_mode", "hash_tfidf")
    embed_dim = int(basis.get("embed_dim", FALLBACK_HASH_DIM))
    v_text: np.ndarray | None = None

    if emb_mode == "gemini" and allow_api and os.environ.get("ECOMOS_AI_OFF") != "1":
        emb = Embedder(cache=root / "creative_library/embeddings.json")
        res = emb.embed([text], task="SEMANTIC_SIMILARITY")
        if res is not None and res.shape[1] == embed_dim:
            v_text = res[0]

    if v_text is None:
        if emb_mode == "hash_tfidf" and basis.get("hash_idf"):
            idf = np.asarray(basis["hash_idf"], dtype=np.float64)
            mat, _ = _hash_tfidf_encode([text], dim=len(idf), idf=idf)
            v_text = mat[0]
        else:
            # Fallback zero-padded or hashed vector matching embed_dim so offline calls never crash
            mat, _ = _hash_tfidf_encode([text], dim=embed_dim)
            v_text = mat[0]

    v_struct = encode_struct_row(attrs, basis.get("struct_vocab") or {})
    combined = np.concatenate([SEM_WEIGHT_EMBED * _l2_rows(v_text), SEM_WEIGHT_STRUCT * v_struct])
    return _l2_rows(combined)


# ---------------------------------------------------------------- core builder

def _store_paths(root: Path, cutoff_date: str) -> tuple[Path, Path, Path]:
    out_dir = root / "outputs/sim_v2"
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = cutoff_date.replace("-", "")
    return out_dir / f"store_{tag}.json", out_dir / f"store_{tag}.npz", out_dir / "vectors.duckdb"


def _warehouse_sig(root: Path) -> str:
    p = root / "warehouse.duckdb"
    if not p.exists():
        return "missing"
    st = p.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def _persist_duckdb(
    db_path: Path,
    meta: dict[str, Any],
    entities: list[dict[str, Any]],
    traj_rows: list[tuple],
) -> None:
    """Persist queryable vector tables into companion `outputs/sim_v2/vectors.duckdb`."""
    try:
        con = open_db(str(db_path))
        con.execute("""
            CREATE TABLE IF NOT EXISTS sim_vector_meta (
                cutoff_date VARCHAR PRIMARY KEY,
                built_at VARCHAR,
                warehouse_sig VARCHAR,
                n_ads INTEGER,
                n_adsets INTEGER,
                n_campaigns INTEGER,
                breakeven_roas DOUBLE,
                baseline_roas DOUBLE,
                pooled_b DOUBLE,
                embedding_mode VARCHAR,
                backtest_json VARCHAR
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS sim_creative_vectors (
                cutoff_date VARCHAR,
                level VARCHAR,
                entity_id VARCHAR,
                entity_name VARCHAR,
                campaign_id VARCHAR,
                campaign_name VARCHAR,
                adset_id VARCHAR,
                adset_name VARCHAR,
                format VARCHAR,
                funnel_stage VARCHAR,
                audience_type VARCHAR,
                bucket VARCHAR,
                is_live BOOLEAN,
                active_days INTEGER,
                first_day VARCHAR,
                last_day VARCHAR,
                spend DOUBLE,
                revenue DOUBLE,
                purchases DOUBLE,
                roas DOUBLE,
                gp DOUBLE,
                decay_lambda DOUBLE,
                elasticity_b DOUBLE,
                sem_x DOUBLE, sem_y DOUBLE, sem_z DOUBLE,
                perf_x DOUBLE, perf_y DOUBLE, perf_z DOUBLE,
                joint_x DOUBLE, joint_y DOUBLE, joint_z DOUBLE,
                summary_json VARCHAR
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS sim_creative_trajectories (
                cutoff_date VARCHAR,
                ad_id VARCHAR,
                age_day INTEGER,
                day_date VARCHAR,
                spend DOUBLE,
                revenue DOUBLE,
                roas DOUBLE,
                frequency DOUBLE,
                ctr DOUBLE,
                cvr DOUBLE
            )
        """)
        cut = meta["cutoff_date"]
        con.execute("DELETE FROM sim_vector_meta WHERE cutoff_date = ?", [cut])
        con.execute("DELETE FROM sim_creative_vectors WHERE cutoff_date = ?", [cut])
        con.execute("DELETE FROM sim_creative_trajectories WHERE cutoff_date = ?", [cut])

        con.execute(
            "INSERT INTO sim_vector_meta VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                cut, meta["built_at"], meta["warehouse_sig"],
                meta["n_ads"], meta["n_adsets"], meta["n_campaigns"],
                meta["breakeven_roas"], meta["baseline_roas"], meta["pooled_b"],
                meta["embedding_mode"], json.dumps(meta.get("backtest")),
            ],
        )
        if entities:
            vec_df = pd.DataFrame([
                {
                    "cutoff_date": cut,
                    "level": e["level"],
                    "entity_id": e["entity_id"],
                    "entity_name": e["entity_name"],
                    "campaign_id": e.get("campaign_id") or "",
                    "campaign_name": e.get("campaign_name") or "",
                    "adset_id": e.get("adset_id") or "",
                    "adset_name": e.get("adset_name") or "",
                    "format": e.get("format") or "",
                    "funnel_stage": e.get("funnel_stage") or "",
                    "audience_type": e.get("audience_type") or "",
                    "bucket": e.get("bucket") or "early_signal",
                    "is_live": bool(e.get("is_live")),
                    "active_days": int(e.get("active_days") or 0),
                    "first_day": e.get("first_day") or "",
                    "last_day": e.get("last_day") or "",
                    "spend": float(e.get("spend") or 0.0),
                    "revenue": float(e.get("revenue") or 0.0),
                    "purchases": float(e.get("purchases") or 0.0),
                    "roas": float(e.get("roas") or 0.0),
                    "gp": float(e.get("gp") or 0.0),
                    "decay_lambda": float(e.get("decay_lambda") or 0.0),
                    "elasticity_b": float(e.get("elasticity_b") or 0.8),
                    "sem_x": e["coords"]["sem"][0], "sem_y": e["coords"]["sem"][1], "sem_z": e["coords"]["sem"][2],
                    "perf_x": e["coords"]["perf"][0], "perf_y": e["coords"]["perf"][1], "perf_z": e["coords"]["perf"][2],
                    "joint_x": e["coords"]["joint"][0], "joint_y": e["coords"]["joint"][1], "joint_z": e["coords"]["joint"][2],
                    "summary_json": json.dumps(e.get("attrs") or {}, ensure_ascii=False),
                }
                for e in entities
            ])
            con.register("_vec_df", vec_df)
            con.execute("INSERT INTO sim_creative_vectors SELECT * FROM _vec_df")
            con.unregister("_vec_df")

        if traj_rows:
            t_df = pd.DataFrame(
                traj_rows,
                columns=["cutoff_date", "ad_id", "age_day", "day_date", "spend", "revenue", "roas", "frequency", "ctr", "cvr"],
            )
            con.register("_t_df", t_df)
            con.execute("INSERT INTO sim_creative_trajectories SELECT * FROM _t_df")
            con.unregister("_t_df")
        con.close()
    except Exception:
        # Companion DuckDB is an analytical mirror; never fail the primary cache if locked
        pass


def build_vector_store(
    root: str | Path,
    *,
    cutoff_date: str | None = None,
    backtest: bool = False,
    refresh: bool = False,
    allow_api: bool = True,
) -> dict[str, Any]:
    """Build or load the frozen Dual-Space Creative Vector Store for a brand workspace."""
    root = Path(root)
    wh_path = root / "warehouse.duckdb"
    if not wh_path.exists():
        raise FileNotFoundError(f"warehouse.duckdb not found in {root}")

    con = wh_connect(wh_path, read_only=True)
    try:
        max_date = _max_warehouse_date(con)
        if backtest and not cutoff_date:
            cutoff = (date.fromisoformat(max_date) - timedelta(days=30)).isoformat()
        else:
            cutoff = (cutoff_date or max_date)[:10]
            if cutoff > max_date:
                cutoff = max_date

        sig = f"{_warehouse_sig(root)}:{STORE_SCHEMA_VERSION}"
        ai_flag = "off" if (not allow_api or os.environ.get("ECOMOS_AI_OFF") == "1") else "on"
        root_s = str(root.resolve())

        if not refresh:
            hit = _mem_get(root_s, cutoff, sig, ai_flag)
            if hit is not None:
                return hit

            json_p, npz_p, _ = _store_paths(root, cutoff)
            if json_p.exists() and npz_p.exists():
                try:
                    meta_doc = json.loads(json_p.read_text(encoding="utf-8"))
                    if meta_doc.get("meta", {}).get("warehouse_sig") == sig:
                        if ai_flag == "off" or meta_doc.get("meta", {}).get("embedding_mode") == "gemini":
                            arrs = np.load(npz_p)
                            store = {
                                "meta": meta_doc["meta"],
                                "basis": meta_doc["basis"],
                                "entities": meta_doc["entities"],
                                "ad_trajectories": _Trajectories(meta_doc.get("ad_trajectories") or {}),
                                "vectors": {k: arrs[k] for k in arrs.files},
                                "index": {
                                    (e["level"], e["entity_id"]): idx
                                    for idx, e in enumerate(meta_doc["entities"])
                                },
                            }
                            _mem_put(root_s, cutoff, sig, ai_flag, store)
                            return store
                except Exception:
                    pass

        # ---------------- Extract raw data <= cutoff_date ----------------
        be = _breakeven_roas(root)
        mdi_cols = _table_cols(con, "meta_daily_insights")
        has_promo = "is_promo_day" in mdi_cols
        has_freq = "frequency" in mdi_cols
        has_clicks = "link_clicks" in mdi_cols
        has_impr = "impressions" in mdi_cols
        has_purch = "purchases" in mdi_cols
        has_v3s = "video_3s_plays" in mdi_cols
        has_thru = "thruplays" in mdi_cols

        promo_sel = "COALESCE(is_promo_day, FALSE)" if has_promo else "FALSE"
        freq_sel = "COALESCE(frequency, 0.0)" if has_freq else "0.0"
        clk_sel = "COALESCE(link_clicks, 0.0)" if has_clicks else "0.0"
        imp_sel = "COALESCE(impressions, 0.0)" if has_impr else "0.0"
        pur_sel = "COALESCE(purchases, 0.0)" if has_purch else "0.0"
        v3s_sel = "COALESCE(video_3s_plays, 0.0)" if has_v3s else "0.0"
        thru_sel = "COALESCE(thruplays, 0.0)" if has_thru else "0.0"

        # Ad-level daily rows <= cutoff
        ad_daily = con.execute(f"""
            SELECT
                CAST(date AS VARCHAR) AS date_str,
                CAST(entity_id AS VARCHAR) AS ad_id,
                ANY_VALUE(entity_name) AS ad_name,
                CAST(ANY_VALUE(adset_id) AS VARCHAR) AS adset_id,
                CAST(ANY_VALUE(campaign_id) AS VARCHAR) AS campaign_id,
                SUM(COALESCE(spend, 0.0)) AS spend,
                SUM(COALESCE(purchase_value, 0.0)) AS purchase_value,
                SUM({pur_sel}) AS purchases,
                SUM({imp_sel}) AS impressions,
                SUM({clk_sel}) AS link_clicks,
                SUM({v3s_sel}) AS video_3s_plays,
                SUM({thru_sel}) AS thruplays,
                AVG({freq_sel}) AS frequency,
                BOOL_OR({promo_sel}) AS is_promo_day
            FROM meta_daily_insights
            WHERE level = 'ad' AND CAST(date AS DATE) <= CAST(? AS DATE) AND COALESCE(spend, 0) > 0
            GROUP BY 1, 2
            ORDER BY 2, 1
        """, [cutoff]).fetchdf()

        # Fallback if a minimal test brand only has campaign rows
        use_level = "ad"
        if len(ad_daily) == 0:
            use_level = "campaign"
            ad_daily = con.execute(f"""
                SELECT
                    CAST(date AS VARCHAR) AS date_str,
                    CAST(entity_id AS VARCHAR) AS ad_id,
                    ANY_VALUE(entity_name) AS ad_name,
                    CAST(entity_id AS VARCHAR) AS adset_id,
                    CAST(entity_id AS VARCHAR) AS campaign_id,
                    SUM(COALESCE(spend, 0.0)) AS spend,
                    SUM(COALESCE(purchase_value, 0.0)) AS purchase_value,
                    SUM({pur_sel}) AS purchases,
                    SUM({imp_sel}) AS impressions,
                    SUM({clk_sel}) AS link_clicks,
                    AVG({freq_sel}) AS frequency,
                    BOOL_OR({promo_sel}) AS is_promo_day
                FROM meta_daily_insights
                WHERE level = 'campaign' AND CAST(date AS DATE) <= CAST(? AS DATE) AND COALESCE(spend, 0) > 0
                GROUP BY 1, 2
                ORDER BY 2, 1
            """, [cutoff]).fetchdf()

        # Campaign & adset names
        camp_names: dict[str, str] = {}
        adset_names: dict[str, str] = {}
        for lvl, dst in (("campaign", camp_names), ("adset", adset_names)):
            rows = con.execute("""
                SELECT CAST(entity_id AS VARCHAR), ANY_VALUE(entity_name)
                FROM meta_daily_insights
                WHERE level = ? AND CAST(date AS DATE) <= CAST(? AS DATE)
                GROUP BY 1
            """, [lvl, cutoff]).fetchall()
            for eid, ename in rows:
                if eid and ename:
                    dst[str(eid)] = str(ename)

        # Account baseline ROAS (trailing 30 days up to cutoff)
        cut_dt = date.fromisoformat(cutoff)
        base_start = (cut_dt - timedelta(days=30)).isoformat()
        base_row = con.execute("""
            SELECT SUM(COALESCE(spend, 0)), SUM(COALESCE(purchase_value, 0))
            FROM meta_daily_insights
            WHERE level = 'campaign'
              AND CAST(date AS DATE) > CAST(? AS DATE)
              AND CAST(date AS DATE) <= CAST(? AS DATE)
        """, [base_start, cutoff]).fetchone()
        b_sp = _safe_float(base_row[0]) if base_row else 0.0
        b_rv = _safe_float(base_row[1]) if base_row else 0.0
        if b_sp <= 0 and len(ad_daily):
            b_sp = float(ad_daily["spend"].sum())
            b_rv = float(ad_daily["purchase_value"].sum())
        baseline_roas = (b_rv / b_sp) if b_sp > 0 else be

        # Creative metadata (`meta_creatives`)
        creatives_map: dict[str, dict[str, Any]] = {}
        if _table_exists(con, "meta_creatives"):
            for rec in _used_rows(con, "meta_creatives", _CREATIVE_COLS):
                aid = _clean_str(rec.get("ad_id"))
                if aid:
                    creatives_map[aid] = rec
                    if _clean_str(rec.get("campaign_id")) and _clean_str(rec.get("campaign_name")):
                        camp_names.setdefault(_clean_str(rec["campaign_id"]), _clean_str(rec["campaign_name"]))

        # Creative visual tags (`ad_elements`)
        elements_map: dict[str, dict[str, Any]] = {}
        if _table_exists(con, "ad_elements"):
            for rec in _used_rows(con, "ad_elements", _ELEMENT_COLS):
                aid = _clean_str(rec.get("ad_id"))
                if aid:
                    elements_map[aid] = rec

        # Audience metadata (`adset_audiences`)
        aud_map: dict[str, dict[str, Any]] = {}
        if _table_exists(con, "adset_audiences"):
            for rec in _used_rows(con, "adset_audiences", _AUDIENCE_COLS):
                asid = _clean_str(rec.get("adset_id"))
                if asid:
                    aud_map[asid] = rec
                    if _clean_str(rec.get("adset_name")):
                        adset_names.setdefault(asid, _clean_str(rec["adset_name"]))
                    if _clean_str(rec.get("campaign_id")) and _clean_str(rec.get("campaign_name")):
                        camp_names.setdefault(_clean_str(rec["campaign_id"]), _clean_str(rec["campaign_name"]))

        # Activity log budget edits <= cutoff (for budget-change elasticity weighting)
        budget_events: dict[str, set[str]] = {}
        if _table_exists(con, "meta_activity_log"):
            al_rows = con.execute("""
                SELECT CAST(object_id AS VARCHAR), CAST(campaign_id AS VARCHAR),
                       SUBSTR(CAST(event_time AS VARCHAR), 1, 10) AS ev_date
                FROM meta_activity_log
                WHERE SUBSTR(CAST(event_time AS VARCHAR), 1, 10) <= ?
                  AND (lower(COALESCE(event_type, '')) LIKE '%budget%'
                       OR lower(COALESCE(change_type, '')) LIKE '%budget%')
            """, [cutoff]).fetchall()
            for oid, cid, evd in al_rows:
                if evd:
                    if oid:
                        budget_events.setdefault(str(oid), set()).add(str(evd))
                    if cid:
                        budget_events.setdefault(str(cid), set()).add(str(evd))
    finally:
        con.close()

    # Optional similarity index enrichment (script beats, visual summaries, local media)
    sim_idx_map: dict[str, dict[str, Any]] = {}
    sim_idx_path = root / "outputs/creative-intel/similarity/index.json"
    if sim_idx_path.exists():
        try:
            sim_doc = json.loads(sim_idx_path.read_text(encoding="utf-8"))
            for row in sim_doc.get("ads") or []:
                aid = _clean_str(row.get("ad_id"))
                if aid:
                    sim_idx_map[aid] = row
        except Exception:
            pass

    # ---------------- Pooled budget elasticity b across ads (7-day rolling windows) ----------------
    num_b = den_b = 0.0
    if len(ad_daily):
        for _, grp in ad_daily.groupby("ad_id", sort=False):
            if len(grp) < 10:
                continue
            s7 = grp["spend"].rolling(7, min_periods=4).mean().to_numpy(dtype=np.float64)
            r7 = grp["purchase_value"].rolling(7, min_periods=4).mean().to_numpy(dtype=np.float64)
            m = (~grp["is_promo_day"].to_numpy(dtype=bool)) & (s7 > 0) & (r7 > 0)
            if m.sum() >= 6:
                lx = np.log(s7[m])
                ly = np.log(r7[m])
                dx = lx - lx.mean()
                num_b += float(np.sum(dx * (ly - ly.mean())))
                den_b += float(np.sum(dx * dx))
    pooled_b = float(np.clip(num_b / den_b, 0.65, 0.98)) if den_b > 1e-6 else 0.82

    # ---------------- Build Ad records + compact lifecycle trajectories ----------------
    live_since = (date.fromisoformat(cutoff) - timedelta(days=LIVE_LOOKBACK_DAYS)).isoformat()
    ad_records: list[dict[str, Any]] = []
    ad_trajectories: dict[str, list[dict[str, Any]]] = {}
    traj_rows_db: list[tuple] = []

    if len(ad_daily):
        # Meaningful spend threshold: 10th percentile of ads or at least 200 units
        sp_by_ad = ad_daily.groupby("ad_id")["spend"].sum()
        min_meaningful_spend = max(200.0, float(np.percentile(sp_by_ad, 20)) if len(sp_by_ad) > 5 else 200.0)
    else:
        min_meaningful_spend = 200.0

    for aid, grp in ad_daily.groupby("ad_id", sort=False):
        aid = str(aid)
        grp = grp.sort_values("date_str")
        spend = float(grp["spend"].sum())
        rev = float(grp["purchase_value"].sum())
        purch = float(grp["purchases"].sum())
        impr = float(grp["impressions"].sum())
        clicks = float(grp["link_clicks"].sum())
        active_days = int(len(grp))
        first_day = str(grp["date_str"].iloc[0])[:10]
        last_day = str(grp["date_str"].iloc[-1])[:10]
        roas = (rev / spend) if spend > 0 else 0.0
        gp = (rev / be - spend) if be > 0 else 0.0
        ctr = (clicks / impr) if impr > 0 else 0.0
        cvr = (purch / clicks) if clicks > 0 else 0.0
        aov = (rev / purch) if purch > 0 else 0.0

        adset_id = _clean_str(grp["adset_id"].iloc[-1])
        camp_id = _clean_str(grp["campaign_id"].iloc[-1])
        cre = creatives_map.get(aid, {})
        ele = elements_map.get(aid, {})
        aud = aud_map.get(adset_id, {})
        sidx = sim_idx_map.get(aid, {})
        sidx_txt = sidx.get("text") if isinstance(sidx.get("text"), dict) else {}
        sidx_lbl = sidx.get("labels") if isinstance(sidx.get("labels"), dict) else {}

        ev_dates = set()
        ev_dates |= budget_events.get(aid, set())
        ev_dates |= budget_events.get(adset_id, set())
        ev_dates |= budget_events.get(camp_id, set())

        decay_lambda, elast_b, freq_slope, age_buckets = _fit_decay_and_elasticity(grp, ev_dates, pooled_b)

        # Open / live strictly means spent money (spend > 0) on cutoff_date itself
        cutoff_rows = grp[grp["date_str"].str.slice(0, 10) == cutoff]
        cutoff_day_spend = float(cutoff_rows["spend"].sum()) if len(cutoff_rows) > 0 else 0.0
        is_live = cutoff_day_spend > 0.0

        # Trailing 14d anchor for stable daily spend & ROAS (avoids single-day lumpy noise)
        recent = grp[grp["date_str"] > live_since]
        recent_spend = float(recent["spend"].sum()) if len(recent) > 0 else 0.0
        recent_rev = float(recent["purchase_value"].sum()) if len(recent) > 0 else 0.0
        recent_days = int(len(recent)) if len(recent) > 0 else 0
        recent_daily_spend = (
            (recent_spend / recent_days) if recent_days > 0 else (cutoff_day_spend if cutoff_day_spend > 0 else spend / max(active_days, 1))
        )
        recent_roas = (recent_rev / recent_spend) if recent_spend > 0 else roas

        bucket = _classify_bucket(active_days, spend, roas, be, decay_lambda, age_buckets, min_meaningful_spend)
        vid_len = _safe_float(ele.get("video_lengths_s") or cre.get("video_lengths_s"), 0.0)
        fmt = _clean_str(ele.get("format") or cre.get("format") or sidx.get("format")) or ("video" if vid_len > 0 else "image")

        attrs = {
            "format": fmt,
            "video_band": _video_band(vid_len),
            "funnel_stage": _clean_str(aud.get("funnel_stage") or sidx.get("role")) or "TOF",
            "audience_type": _clean_str(aud.get("audience_type")) or "broad",
            "gender_target": _clean_str(aud.get("gender_target")) or "all",
            "age_range": _clean_str(aud.get("age_range")) or "18-65",
            "placements": _clean_str(aud.get("placements")) or "auto",
            "el_angle": _clean_str(ele.get("el_angle") or sidx_lbl.get("angle")),
            "el_aspect_ratio": _clean_str(ele.get("el_aspect_ratio") or sidx_lbl.get("aspect_ratio")),
            "el_v2_shoot_style": _clean_str(ele.get("el_v2_shoot_style")),
            "el_v2_shot_type": _clean_str(ele.get("el_v2_shot_type")),
            "el_v2_setting": _clean_str(ele.get("el_v2_setting")),
            "el_v2_styling": _clean_str(ele.get("el_v2_styling")),
            "el_v2_product_scale": _clean_str(ele.get("el_v2_product_scale")),
            "el_v2_talent_gender": _clean_str(ele.get("el_v2_talent_gender")),
            "el_v2_text_overlay_type": _clean_str(ele.get("el_v2_text_overlay_type")),
            "el_hook_type": _clean_str(ele.get("el_hook_type") or sidx_lbl.get("hook_type")),
            "el_offer_type": _clean_str(ele.get("el_offer_type") or sidx_lbl.get("offer_type")),
            "el_summary": _clean_str(sidx_txt.get("summary")),
            "el_hook_note": _clean_str(sidx_txt.get("hook")),
            "el_transcript": _clean_str(sidx_txt.get("transcript")),
            "beats": " > ".join(sidx.get("beats") or []) if isinstance(sidx.get("beats"), list) else "",
            "headline": _clean_str(cre.get("headline") or sidx_txt.get("headline")),
            "primary_text": _clean_str(cre.get("primary_text") or sidx_txt.get("primary_text")),
            "cta": _clean_str(cre.get("cta") or ele.get("cta_button")),
            "thumb_stop_score": _safe_float(ele.get("el_thumb_stop_score"), 5.0),
            "product_clarity_score": _safe_float(ele.get("el_product_clarity_score"), 5.0),
            "brand_fit_score": _safe_float(ele.get("el_brand_fit_score"), 5.0),
            "thumbnail_url": _clean_str(cre.get("thumbnail_url") or cre.get("image_url")),
            "media": sidx.get("media") if isinstance(sidx.get("media"), list) else [],
        }

        ad_name = _clean_str(grp["ad_name"].iloc[-1]) or _clean_str(cre.get("ad_name")) or aid
        camp_name = camp_names.get(camp_id) or _clean_str(cre.get("campaign_name")) or camp_id
        adset_name = adset_names.get(adset_id) or adset_id

        v3s_sum = float(grp["video_3s_plays"].sum()) if "video_3s_plays" in grp.columns else 0.0
        thru_sum = float(grp["thruplays"].sum()) if "thruplays" in grp.columns else 0.0
        hook_rate_3s = round(v3s_sum / impr, 4) if impr > 0 and v3s_sum > 0 else None
        hold_rate = round(thru_sum / v3s_sum, 4) if v3s_sum > 0 and thru_sum > 0 else None
        if hook_rate_3s is not None:
            if hook_rate_3s >= 0.30 and (hold_rate or 0) >= 0.25:
                hook_pattern = "Fast Visual Hook + Strong Hold"
            elif hook_rate_3s >= 0.28:
                hook_pattern = "Fast Visual Hook"
            elif (hold_rate or 0) >= 0.28:
                hook_pattern = "Story/Demo Hold"
            else:
                hook_pattern = "Weak Opening (<25% 3s)"
        else:
            hook_pattern = "Static / Catalog"

        rec = {
            "level": "ad",
            "entity_id": aid,
            "entity_name": ad_name,
            "campaign_id": camp_id,
            "campaign_name": camp_name,
            "adset_id": adset_id,
            "adset_name": adset_name,
            "format": fmt,
            "hook_rate_3s": hook_rate_3s,
            "hold_rate": hold_rate,
            "hook_pattern": hook_pattern,
            "funnel_stage": attrs["funnel_stage"],
            "audience_type": attrs["audience_type"],
            "bucket": bucket,
            "is_live": is_live,
            "active_days": active_days,
            "first_day": first_day,
            "last_day": last_day,
            "spend": round(spend, 2),
            "revenue": round(rev, 2),
            "purchases": round(purch, 2),
            "roas": round(roas, 3),
            "gp": round(gp, 2),
            "ctr": round(ctr, 5),
            "cvr": round(cvr, 5),
            "aov": round(aov, 2),
            "cutoff_day_spend": round(cutoff_day_spend, 2),
            "recent_daily_spend": round(recent_daily_spend, 2),
            "recent_roas": round(recent_roas, 3),
            "recent_days": recent_days,
            "decay_lambda": round(decay_lambda, 5),
            "elasticity_b": round(elast_b, 3),
            "freq_slope": round(freq_slope, 4),
            "age_buckets": {k: (round(v, 3) if v is not None else None) for k, v in age_buckets.items()},
            "budget_events_count": len(ev_dates),
            "attrs": attrs,
        }
        rec["_sem_text"] = _build_semantic_text({**attrs, "ad_name": ad_name, "campaign_name": camp_name, "entity_id": aid})
        ad_records.append(rec)

        # Compact trajectory (store last 45 active days for charts + first 30 age days for cohort alignment)
        t_list = []
        for idx_day, row in enumerate(grp.itertuples(index=False), start=1):
            sp_d = float(row.spend)
            rv_d = float(row.purchase_value)
            ro_d = (rv_d / sp_d) if sp_d > 0 else 0.0
            ctr_d = (float(row.link_clicks) / float(row.impressions)) if float(row.impressions) > 0 else 0.0
            cvr_d = (float(row.purchases) / float(row.link_clicks)) if float(row.link_clicks) > 0 else 0.0
            t_list.append({
                "age": idx_day,
                "date": str(row.date_str)[:10],
                "spend": round(sp_d, 2),
                "revenue": round(rv_d, 2),
                "roas": round(ro_d, 3),
                "freq": round(float(row.frequency), 3),
                "promo": bool(row.is_promo_day),
            })
            if idx_day <= 60:
                traj_rows_db.append((
                    cutoff, aid, idx_day, str(row.date_str)[:10],
                    round(sp_d, 2), round(rv_d, 2), round(ro_d, 3),
                    round(float(row.frequency), 3), round(ctr_d, 5), round(cvr_d, 5),
                ))
        ad_trajectories[aid] = t_list[-60:]

    # ---------------- Encode Dual Spaces (v_sem, v_perf, v_joint) ----------------
    n_ads = len(ad_records)
    sem_texts = [r["_sem_text"] for r in ad_records]
    struct_vocab = _encode_struct_vocab([r["attrs"] for r in ad_records])

    embedding_mode = "hash_tfidf"
    hash_idf: list[float] | None = None
    embed_mat: np.ndarray | None = None

    if n_ads > 0 and allow_api and os.environ.get("ECOMOS_AI_OFF") != "1":
        emb = Embedder(cache=root / "creative_library/embeddings.json")
        if emb.key or emb.cache:
            embed_mat = emb.embed(sem_texts, task="SEMANTIC_SIMILARITY")
            if embed_mat is not None and embed_mat.shape[0] == n_ads:
                embedding_mode = "gemini"

    if embed_mat is None:
        if n_ads > 0:
            embed_mat, idf_arr = _hash_tfidf_encode(sem_texts, dim=FALLBACK_HASH_DIM)
            hash_idf = idf_arr.tolist()
        else:
            embed_mat = np.zeros((0, FALLBACK_HASH_DIM), dtype=np.float64)
            hash_idf = [1.0] * FALLBACK_HASH_DIM

    embed_dim = int(embed_mat.shape[1]) if embed_mat.ndim == 2 else FALLBACK_HASH_DIM
    struct_mat = np.vstack([encode_struct_row(r["attrs"], struct_vocab) for r in ad_records]) if n_ads > 0 else np.zeros((0, 3), dtype=np.float64)
    v_sem_ads = _l2_rows(np.hstack([SEM_WEIGHT_EMBED * _l2_rows(embed_mat), SEM_WEIGHT_STRUCT * struct_mat])) if n_ads > 0 else np.zeros((0, embed_dim + struct_mat.shape[1]), dtype=np.float64)

    # Performance vector v_perf (14-d)
    med_ctr = float(np.median([r["ctr"] for r in ad_records if r["ctr"] > 0])) if any(r["ctr"] > 0 for r in ad_records) else 0.01
    med_cvr = float(np.median([r["cvr"] for r in ad_records if r["cvr"] > 0])) if any(r["cvr"] > 0 for r in ad_records) else 0.02
    med_aov = float(np.median([r["aov"] for r in ad_records if r["aov"] > 0])) if any(r["aov"] > 0 for r in ad_records) else 2000.0

    perf_raw = []
    for r in ad_records:
        ro = max(r["roas"], 0.05)
        w1 = r["age_buckets"].get("w1") or ro
        w2 = r["age_buckets"].get("w2") or w1
        w34 = r["age_buckets"].get("w34") or w2
        mat = r["age_buckets"].get("mature") or w34
        gp_margin = float(np.clip(r["gp"] / max(r["spend"], 1.0), -1.0, 4.0))
        perf_raw.append([
            math.log(ro / max(baseline_roas, 0.25)),
            gp_margin,
            float(np.clip(w2 / max(w1, 0.1), 0.1, 2.5)),
            float(np.clip(w34 / max(w1, 0.1), 0.1, 2.5)),
            float(np.clip(mat / max(w1, 0.1), 0.1, 2.5)),
            -r["decay_lambda"] * 50.0,  # higher = holds up better
            r["elasticity_b"],
            math.log1p(r["spend"]),
            math.log1p(r["active_days"]),
            math.log(max(r["ctr"], 1e-4) / max(med_ctr, 1e-4)),
            math.log(max(r["cvr"], 1e-4) / max(med_cvr, 1e-4)),
            math.log(max(r["aov"], 10.0) / max(med_aov, 10.0)),
            -r["freq_slope"],
            1.0 if r["roas"] >= be else -1.0,
        ])

    if n_ads > 0:
        P = np.asarray(perf_raw, dtype=np.float64)
        p_mean = P.mean(axis=0)
        p_std = P.std(axis=0)
        p_std = np.where(p_std > 1e-6, p_std, 1.0)
        v_perf_ads = _l2_rows(np.clip((P - p_mean) / p_std, -3.0, 3.0))
        v_joint_ads = _l2_rows(np.hstack([JOINT_WEIGHT_SEM * v_sem_ads, JOINT_WEIGHT_PERF * v_perf_ads]))
    else:
        v_perf_ads = np.zeros((0, 14), dtype=np.float64)
        v_joint_ads = np.zeros((0, v_sem_ads.shape[1] + 14), dtype=np.float64)

    # Fit 3D SVD bases on Ad vectors (so Ads, Ad Sets, Campaigns, and New Uploads share ONE unified 3D coordinate system!)
    sem_xyz_ads, basis_sem = _fit_svd_3d(v_sem_ads)
    perf_xyz_ads, basis_perf = _fit_svd_3d(v_perf_ads)
    joint_xyz_ads, basis_joint = _fit_svd_3d(v_joint_ads)

    for i, r in enumerate(ad_records):
        r.pop("_sem_text", None)
        r["coords"] = {
            "sem": [round(float(x), 4) for x in sem_xyz_ads[i]],
            "perf": [round(float(x), 4) for x in perf_xyz_ads[i]],
            "joint": [round(float(x), 4) for x in joint_xyz_ads[i]],
        }

    # ---------------- Bottom-Up Roll-Up: Ad -> Ad Set -> Campaign ----------------
    def _rollup(level: str, key_field: str, name_field: str) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray, np.ndarray]:
        groups: dict[str, list[int]] = {}
        for i, r in enumerate(ad_records):
            gid = _clean_str(r.get(key_field))
            if gid:
                groups.setdefault(gid, []).append(i)
        out_recs: list[dict[str, Any]] = []
        sem_list, perf_list, joint_list = [], [], []
        for gid, idxs in groups.items():
            spends = np.array([max(ad_records[i]["spend"], 1.0) for i in idxs], dtype=np.float64)
            w = spends / spends.sum()
            vs = _l2_rows(np.sum(v_sem_ads[idxs] * w[:, None], axis=0))
            vp = _l2_rows(np.sum(v_perf_ads[idxs] * w[:, None], axis=0))
            vj = _l2_rows(np.concatenate([JOINT_WEIGHT_SEM * vs, JOINT_WEIGHT_PERF * vp]))

            tot_spend = float(sum(ad_records[i]["spend"] for i in idxs))
            tot_rev = float(sum(ad_records[i]["revenue"] for i in idxs))
            tot_purch = float(sum(ad_records[i]["purchases"] for i in idxs))
            tot_gp = (tot_rev / be - tot_spend) if be > 0 else 0.0
            tot_roas = (tot_rev / tot_spend) if tot_spend > 0 else 0.0
            live_idxs = [i for i in idxs if ad_records[i]["is_live"]]
            rec_daily = float(sum(ad_records[i]["recent_daily_spend"] for i in live_idxs)) if live_idxs else (tot_spend / max(max(ad_records[i]["active_days"] for i in idxs), 1))
            rec_sp_sum = float(sum(ad_records[i]["recent_daily_spend"] * max(ad_records[i]["recent_days"], 1) for i in live_idxs))
            rec_rv_sum = float(sum(ad_records[i]["recent_daily_spend"] * max(ad_records[i]["recent_days"], 1) * ad_records[i]["recent_roas"] for i in live_idxs))
            rec_roas = (rec_rv_sum / rec_sp_sum) if rec_sp_sum > 0 else tot_roas

            decay_w = float(np.sum([ad_records[i]["decay_lambda"] * wt for i, wt in zip(idxs, w)]))
            elast_w = float(np.sum([ad_records[i]["elasticity_b"] * wt for i, wt in zip(idxs, w)]))
            active_days = int(max(ad_records[i]["active_days"] for i in idxs))
            first_day = min(ad_records[i]["first_day"] for i in idxs)
            last_day = max(ad_records[i]["last_day"] for i in idxs)

            # Dominant attributes from top-spending child ad
            top_i = idxs[int(np.argmax(spends))]
            top_ad = ad_records[top_i]
            bucket = _classify_bucket(active_days, tot_spend, tot_roas, be, decay_w, top_ad["age_buckets"], min_meaningful_spend)

            children_sorted = sorted(idxs, key=lambda i: (-int(ad_records[i]["is_live"]), -ad_records[i]["spend"]))
            out_recs.append({
                "level": level,
                "entity_id": gid,
                "entity_name": _clean_str(top_ad.get(name_field)) or gid,
                "campaign_id": top_ad["campaign_id"],
                "campaign_name": top_ad["campaign_name"],
                "adset_id": gid if level == "adset" else "",
                "adset_name": _clean_str(top_ad.get("adset_name")) if level == "adset" else "",
                "format": top_ad["format"],
                "funnel_stage": top_ad["funnel_stage"],
                "audience_type": top_ad["audience_type"],
                "bucket": bucket,
                "is_live": len(live_idxs) > 0,
                "active_days": active_days,
                "first_day": first_day,
                "last_day": last_day,
                "spend": round(tot_spend, 2),
                "revenue": round(tot_rev, 2),
                "purchases": round(tot_purch, 2),
                "roas": round(tot_roas, 3),
                "gp": round(tot_gp, 2),
                "cutoff_day_spend": round(float(sum(ad_records[i].get("cutoff_day_spend", 0.0) for i in live_idxs)), 2),
            "recent_daily_spend": round(rec_daily, 2),
                "recent_roas": round(rec_roas, 3),
                "recent_days": max((ad_records[i]["recent_days"] for i in live_idxs), default=0),
                "decay_lambda": round(decay_w, 5),
                "elasticity_b": round(elast_w, 3),
                "child_count": len(idxs),
                "live_child_count": len(live_idxs),
                "child_ad_ids": [ad_records[i]["entity_id"] for i in children_sorted[:25]],
                "attrs": {
                    "format": top_ad["format"],
                    "funnel_stage": top_ad["funnel_stage"],
                    "audience_type": top_ad["audience_type"],
                    "gender_target": top_ad["attrs"].get("gender_target"),
                    "age_range": top_ad["attrs"].get("age_range"),
                    "placements": top_ad["attrs"].get("placements"),
                    "el_angle": top_ad["attrs"].get("el_angle"),
                },
                "coords": {
                    "sem": project_with_basis(vs, basis_sem),
                    "perf": project_with_basis(vp, basis_perf),
                    "joint": project_with_basis(vj, basis_joint),
                },
            })
            sem_list.append(vs)
            perf_list.append(vp)
            joint_list.append(vj)
        if not out_recs:
            return [], np.zeros((0, v_sem_ads.shape[1])), np.zeros((0, v_perf_ads.shape[1])), np.zeros((0, v_joint_ads.shape[1]))
        return out_recs, np.vstack(sem_list), np.vstack(perf_list), np.vstack(joint_list)

    adset_recs, v_sem_as, v_perf_as, v_joint_as = _rollup("adset", "adset_id", "adset_name")
    camp_recs, v_sem_ca, v_perf_ca, v_joint_ca = _rollup("campaign", "campaign_id", "campaign_name")

    entities = ad_records + adset_recs + camp_recs
    v_sem_all = np.vstack([m for m in (v_sem_ads, v_sem_as, v_sem_ca) if len(m)]) if entities else np.zeros((0, 1))
    v_perf_all = np.vstack([m for m in (v_perf_ads, v_perf_as, v_perf_ca) if len(m)]) if entities else np.zeros((0, 14))
    v_joint_all = np.vstack([m for m in (v_joint_ads, v_joint_as, v_joint_ca) if len(m)]) if entities else np.zeros((0, 15))

    bucket_counts = {}
    for r in ad_records:
        bucket_counts[r["bucket"]] = bucket_counts.get(r["bucket"], 0) + 1

    meta = {
        "cutoff_date": cutoff,
        "max_warehouse_date": max_date,
        "backtest_mode": bool(backtest),
        "built_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "warehouse_sig": sig,
        "source_level": use_level,
        "n_ads": len(ad_records),
        "n_adsets": len(adset_recs),
        "n_campaigns": len(camp_recs),
        "n_live_ads": sum(1 for r in ad_records if r["is_live"]),
        "n_live_adsets": sum(1 for r in adset_recs if r["is_live"]),
        "n_live_campaigns": sum(1 for r in camp_recs if r["is_live"]),
        "breakeven_roas": round(be, 3),
        "baseline_roas": round(baseline_roas, 3),
        "pooled_b": round(pooled_b, 3),
        "embedding_mode": embedding_mode,
        "bucket_counts": bucket_counts,
        "buckets": BUCKETS,
    }
    basis = {
        "embedding_mode": embedding_mode,
        "embed_dim": embed_dim,
        "hash_idf": hash_idf,
        "struct_vocab": struct_vocab,
        "sem": basis_sem,
        "perf": basis_perf,
        "joint": basis_joint,
    }

    # Save caches & companion DuckDB
    json_p, npz_p, db_p = _store_paths(root, cutoff)
    json_p.write_text(
        json.dumps({"meta": meta, "basis": basis, "entities": entities, "ad_trajectories": ad_trajectories},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    np.savez_compressed(npz_p, v_sem=v_sem_all, v_perf=v_perf_all, v_joint=v_joint_all)
    _persist_duckdb(db_p, meta, entities, traj_rows_db)

    store = {
        "meta": meta,
        "basis": basis,
        "entities": entities,
        "ad_trajectories": _Trajectories(ad_trajectories),
        "vectors": {"v_sem": v_sem_all, "v_perf": v_perf_all, "v_joint": v_joint_all},
        "index": {(e["level"], e["entity_id"]): i for i, e in enumerate(entities)},
    }
    _mem_put(root_s, cutoff, sig, ai_flag, store)
    return store


# ---------------------------------------------------------------- query APIs

_CLUSTER_STOPWORDS = {
    "ad", "ads", "new", "copy", "tof", "mof", "bof", "cbo", "abo", "bl", "fb", "ig",
    "meta", "campaign", "adset", "set", "test", "testing", "launch", "scale", "scaling",
    "static", "video", "image", "reel", "reels", "story", "stories", "post", "feed",
    "broad", "combo", "audiences", "audience", "all", "the", "and", "for", "with", "from",
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "sale", "offer", "promo", "v1", "v2", "v3", "v4", "final", "edit", "creative", "creatives",
    "auto", "plus", "advantage", "india", "pan", "web", "shop", "store", "site", "d2c",
}


def _cluster_key_and_label(n: dict[str, Any]) -> tuple[str, str]:
    """Derive a clean, brand-generic theme/pocket label from an entity's metadata."""
    aud = str(n.get("audience_type") or "broad").lower()
    fmt_raw = str(n.get("format") or "ad").lower()
    fmt = {
        "single_image": "Static",
        "image": "Static",
        "video": "Video",
        "carousel": "Carousel",
        "catalog_dpa": "Catalog DPA",
        "dynamic_creative": "Dynamic",
    }.get(fmt_raw, fmt_raw.replace("_", " ").title())
    if aud in ("retargeting", "past_buyers"):
        return f"ret_{fmt_raw}", f"Retargeting · {fmt}"
    if aud == "lookalike":
        return f"lal_{fmt_raw}", f"Lookalike · {fmt}"

    angle = str(n.get("angle") or "").strip()
    if angle and angle.lower() not in ("unknown", "none", "other", "general"):
        clean_ang = re.sub(r"[^a-zA-Z0-9 ]+", " ", angle).strip()
        words = [w for w in clean_ang.split() if len(w) > 2 and w.lower() not in _CLUSTER_STOPWORDS]
        if words:
            tok = " ".join(words[:2]).title()
            return f"ang_{tok.lower()}_{fmt_raw}", f"{tok} · {fmt}"

    text = f"{n.get('adset_name') or ''} {n.get('campaign_name') or ''} {n.get('name') or ''}"
    tokens = re.findall(r"[A-Za-z][A-Za-z]{2,}", text)
    for tok in tokens:
        tl = tok.lower()
        if tl not in _CLUSTER_STOPWORDS and not tl.isdigit():
            label = tok.capitalize()
            return f"tok_{tl}_{fmt_raw}", f"{label} · {fmt}"
    stage = str(n.get("funnel_stage") or "TOF").upper()
    return f"stg_{stage}_{fmt_raw}", f"{stage} · {fmt}"


def _compute_clusters_and_axes(
    nodes: list[dict[str, Any]],
    space: str,
    be: float,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    """Compute spend-ranked human-readable clusters and interpretable axis pole labels."""
    groups: dict[str, dict[str, Any]] = {}
    for n in nodes:
        cid, label = _cluster_key_and_label(n)
        g = groups.get(cid)
        if g is None:
            g = {
                "id": cid, "label": label, "count": 0, "live_count": 0,
                "spend": 0.0, "rev": 0.0, "above_be": 0,
                "w_sum": 0.0,
                "coords": {sp: [0.0, 0.0, 0.0] for sp in ("joint", "sem", "perf")},
                "top_ids": [],
            }
            groups[cid] = g
        sp_amt = max(float(n.get("spend") or 0.0), 1.0)
        g["count"] += 1
        if n.get("is_live"):
            g["live_count"] += 1
        g["spend"] += float(n.get("spend") or 0.0)
        g["rev"] += float(n.get("revenue") or 0.0)
        if float(n.get("roas") or 0.0) >= be:
            g["above_be"] += 1
        g["w_sum"] += sp_amt
        for sp in ("joint", "sem", "perf"):
            c = (n.get("coords") or {}).get(sp) or [0.0, 0.0, 0.0]
            g["coords"][sp][0] += c[0] * sp_amt
            g["coords"][sp][1] += c[1] * sp_amt
            g["coords"][sp][2] += c[2] * sp_amt
        if len(g["top_ids"]) < 5:
            g["top_ids"].append(n["id"])

    clusters: list[dict[str, Any]] = []
    for g in groups.values():
        if g["count"] < 2 and len(nodes) > 15:
            continue
        w = max(g["w_sum"], 1.0)
        avg_roas = g["rev"] / max(g["spend"], 1e-6) if g["spend"] > 0 else 0.0
        clusters.append({
            "id": g["id"],
            "label": g["label"],
            "count": g["count"],
            "live_count": g["live_count"],
            "spend": round(g["spend"], 2),
            "avg_roas": round(avg_roas, 3),
            "pct_above_be": round(100.0 * g["above_be"] / max(g["count"], 1), 1),
            "coords": {
                sp: [round(v / w, 4) for v in g["coords"][sp]]
                for sp in ("joint", "sem", "perf")
            },
            "top_entity_ids": g["top_ids"],
        })
    clusters.sort(key=lambda c: (-c["spend"], -c["count"]))
    clusters = clusters[:8]

    def _pole_label(sp_key: str, axis_idx: int) -> dict[str, str]:
        if sp_key == "perf":
            if axis_idx == 0:
                return {"neg": "Lower ROAS / higher fatigue", "pos": "Higher ROAS & retention", "name": "Profitability & durability"}
            if axis_idx == 1:
                return {"neg": "Short-lived / narrow", "pos": "Long-running scale", "name": "Scale & longevity"}
            return {"neg": "High CPA / low CVR", "pos": "Efficient conversion", "name": "Funnel efficiency"}
        if not nodes:
            return {"neg": "Cluster A", "pos": "Cluster B", "name": f"Axis {axis_idx + 1}"}
        ordered = sorted(nodes, key=lambda x: ((x.get("coords") or {}).get(sp_key) or [0, 0, 0])[axis_idx])
        k = max(3, min(25, len(ordered) // 8))
        lo_slice, hi_slice = ordered[:k], ordered[-k:]
        def _dom(sl: list[dict[str, Any]]) -> str:
            counts: dict[str, float] = {}
            for item in sl:
                _, lbl = _cluster_key_and_label(item)
                counts[lbl] = counts.get(lbl, 0.0) + max(float(item.get("spend") or 0.0), 10.0)
            return max(counts.items(), key=lambda kv: kv[1])[0] if counts else "Mixed"
        lo_l, hi_l = _dom(lo_slice), _dom(hi_slice)
        if lo_l == hi_l:
            lo_roas = sum(x.get("revenue", 0) for x in lo_slice) / max(sum(x.get("spend", 0) for x in lo_slice), 1.0)
            hi_roas = sum(x.get("revenue", 0) for x in hi_slice) / max(sum(x.get("spend", 0) for x in hi_slice), 1.0)
            return {
                "neg": f"{lo_l} ({lo_roas:.1f}x)",
                "pos": f"{hi_l} ({hi_roas:.1f}x)",
                "name": "Creative & performance contrast",
            }
        return {"neg": lo_l, "pos": hi_l, "name": f"{lo_l} ↔ {hi_l}"}

    axis_labels = {
        "x": _pole_label(space, 0),
        "y": _pole_label(space, 1),
        "z": _pole_label(space, 2),
    }
    return clusters, axis_labels


_DATE_BOUNDS_CACHE: dict[str, tuple[float, dict[str, str | None]]] = {}


def _warehouse_date_bounds(root: str | Path) -> dict[str, str | None]:
    k = str(Path(root).resolve())
    hit = _DATE_BOUNDS_CACHE.get(k)
    now = time.monotonic() if hasattr(time, "monotonic") else 0.0
    if hit and (now - hit[0]) < 120.0:
        return hit[1]
    res: dict[str, str | None] = {"min_date": None, "max_date": None}
    try:
        con = wh_connect(Path(root), read_only=True)
        try:
            r = con.execute("SELECT MIN(date), MAX(date) FROM meta_daily_insights WHERE spend > 0").fetchone()
            if r and r[0] is not None and r[1] is not None:
                res = {"min_date": str(r[0])[:10], "max_date": str(r[1])[:10]}
        finally:
            con.close()
    except Exception:
        pass
    _DATE_BOUNDS_CACHE[k] = (now, res)
    return res


def get_space_payload(
    root: str | Path,
    *,
    cutoff_date: str | None = None,
    space: str = "joint",
    level: str = "ad",
    backtest: bool = False,
    refresh: bool = False,
    include_backtest_metrics: bool = False,
) -> dict[str, Any]:
    """Return lightweight 3D/2D Vector Map payload for the Console UI."""
    space = space if space in ("sem", "perf", "joint") else "joint"
    level = level if level in ("ad", "adset", "campaign") else "ad"
    store = build_vector_store(root, cutoff_date=cutoff_date, backtest=backtest, refresh=refresh)
    nodes = []
    for e in store["entities"]:
        if e["level"] != level:
            continue
        c = e["coords"][space]
        cid, clbl = _cluster_key_and_label(e)
        compact_coords = {
            sp: [round(v, 3) for v in e["coords"][sp]]
            for sp in ("joint", "sem", "perf")
        }
        nodes.append({
            "id": e["entity_id"],
            "name": e["entity_name"],
            "level": e["level"],
            "campaign_id": e["campaign_id"],
            "campaign_name": e["campaign_name"],
            "adset_id": e["adset_id"],
            "adset_name": e["adset_name"],
            "format": e["format"],
            "funnel_stage": e["funnel_stage"],
            "audience_type": e["audience_type"],
            "bucket": e["bucket"],
            "cluster_id": cid,
            "cluster_label": clbl,
            "is_live": e["is_live"],
            "active_days": e["active_days"],
            "spend": round(float(e["spend"] or 0.0), 1),
            "revenue": round(float(e["revenue"] or 0.0), 1),
            "roas": round(float(e["roas"] or 0.0), 3),
            "gp": round(float(e["gp"] or 0.0), 1),
            "decay_lambda": round(float(e["decay_lambda"] or 0.0), 5),
            "elasticity_b": round(float(e["elasticity_b"] or 0.0), 3),
            "x": round(c[0], 3), "y": round(c[1], 3), "z": round(c[2], 3),
            "coords": compact_coords,
            "angle": (e.get("attrs") or {}).get("el_angle") or "",
            "child_count": e.get("child_count"),
        })
    nodes.sort(key=lambda n: (-int(n["is_live"]), -n["spend"]))
    be = float(store["meta"].get("breakeven_roas") or 2.5)
    clusters, axis_labels = _compute_clusters_and_axes(nodes, space, be)
    bounds = _warehouse_date_bounds(root)
    meta_out = {**store["meta"], "min_date": bounds["min_date"], "max_date": bounds["max_date"]}
    bt = run_backtest_30d(root) if (backtest or include_backtest_metrics) else None
    return {
        "meta": meta_out,
        "space": space,
        "level": level,
        "explained_variance": store["basis"][space]["explained"],
        "clusters": clusters,
        "axis_labels": axis_labels,
        "nodes": nodes,
        "backtest": bt,
    }


def query_neighbors(
    store: dict[str, Any],
    *,
    entity_id: str | None = None,
    level: str = "ad",
    query_v_sem: np.ndarray | None = None,
    space: str = "joint",
    limit: int = 10,
    min_active_days: int = 3,
    target_level: str = "ad",
    exclude_early: bool = False,
) -> dict[str, Any]:
    """Retrieve nearest neighbors reporting semantic similarity and performance similarity separately."""
    entities = store["entities"]
    v_sem = store["vectors"]["v_sem"]
    v_perf = store["vectors"]["v_perf"]
    v_joint = store["vectors"]["v_joint"]

    cand_idxs = [
        i for i, e in enumerate(entities)
        if e["level"] == target_level
        and e["active_days"] >= min_active_days
        and (not exclude_early or e.get("bucket") != "early_signal")
    ]
    if not cand_idxs:
        cand_idxs = [i for i, e in enumerate(entities) if e["level"] == target_level]

    target_rec = None
    if entity_id is not None:
        key = (level, str(entity_id))
        if key not in store["index"]:
            raise ValueError(f"{level} {entity_id} not found in vector store")
        ti = store["index"][key]
        target_rec = entities[ti]
        q_sem = v_sem[ti]
        q_perf = v_perf[ti]
        q_joint = v_joint[ti]
        cand_idxs = [i for i in cand_idxs if i != ti]
    elif query_v_sem is not None:
        q_sem = _l2_rows(query_v_sem)
        q_perf = None
        q_joint = None
        space = "sem"
    else:
        raise ValueError("Provide either entity_id or query_v_sem")

    if not cand_idxs:
        return {"target": target_rec, "neighbors": [], "cohort": {}}

    c_arr = np.asarray(cand_idxs, dtype=int)
    sem_sims = v_sem[c_arr] @ q_sem
    perf_sims = (v_perf[c_arr] @ q_perf) if q_perf is not None else np.zeros(len(c_arr), dtype=np.float64)
    if space == "sem" or q_joint is None:
        scores = sem_sims
    elif space == "perf":
        scores = perf_sims
    else:
        scores = v_joint[c_arr] @ q_joint

    order = np.argsort(-scores)[:max(1, min(limit, len(c_arr)))]
    neighbors = []
    for pos in order:
        idx = int(c_arr[pos])
        e = entities[idx]
        neighbors.append({
            "entity_id": e["entity_id"],
            "entity_name": e["entity_name"],
            "level": e["level"],
            "campaign_name": e["campaign_name"],
            "adset_name": e["adset_name"],
            "format": e["format"],
            "funnel_stage": e["funnel_stage"],
            "audience_type": e["audience_type"],
            "bucket": e["bucket"],
            "is_live": e["is_live"],
            "active_days": e["active_days"],
            "spend": e["spend"],
            "revenue": e["revenue"],
            "roas": e["roas"],
            "gp": e["gp"],
            "decay_lambda": e["decay_lambda"],
            "elasticity_b": e["elasticity_b"],
            "age_buckets": e.get("age_buckets") or {},
            "similarity": round(float(scores[pos]), 4),
            "sem_similarity": round(float(sem_sims[pos]), 4),
            "perf_similarity": round(float(perf_sims[pos]), 4) if q_perf is not None else None,
            "coords": e["coords"],
            "attrs": {
                k: (e.get("attrs") or {}).get(k)
                for k in ("el_angle", "el_aspect_ratio", "el_v2_shoot_style", "el_hook_type", "age_range", "gender_target", "thumbnail_url")
            },
        })

    # Similarity-weighted cohort summary
    w_raw = np.array([max(0.05, n["similarity"] + 0.15) * math.log1p(max(n["spend"], 10.0)) for n in neighbors], dtype=np.float64)
    w_norm = w_raw / w_raw.sum()
    roas_vals = np.array([n["roas"] for n in neighbors], dtype=np.float64)
    lam_vals = np.array([n["decay_lambda"] for n in neighbors], dtype=np.float64)
    b_vals = np.array([n["elasticity_b"] for n in neighbors], dtype=np.float64)
    cohort = {
        "count": len(neighbors),
        "weighted_roas": round(float(np.sum(w_norm * roas_vals)), 3),
        "p20_roas": round(float(np.percentile(roas_vals, 20)), 3),
        "p50_roas": round(float(np.percentile(roas_vals, 50)), 3),
        "p80_roas": round(float(np.percentile(roas_vals, 80)), 3),
        "weighted_decay_lambda": round(float(np.sum(w_norm * lam_vals)), 5),
        "weighted_elasticity_b": round(float(np.sum(w_norm * b_vals)), 3),
        "total_spend": round(float(sum(n["spend"] for n in neighbors)), 2),
        "profitable_share": round(
            sum(1 for n in neighbors if n["roas"] >= store["meta"]["breakeven_roas"]) / len(neighbors), 3
        ),
    }
    return {
        "target": target_rec,
        "target_trajectory": store["ad_trajectories"].get(str(entity_id), []) if (entity_id and level == "ad") else [],
        "neighbors": neighbors,
        "cohort": cohort,
        "space": space,
    }


def run_backtest_30d(root: str | Path) -> dict[str, Any]:
    """Honest 30-day walk-forward holdout: fit strictly <= (max_date - 30d), predict next 30d vs actuals."""
    root = Path(root)
    wh_path = root / "warehouse.duckdb"
    if not wh_path.exists():
        return {"available": False, "reason": "warehouse missing"}

    con = wh_connect(wh_path, read_only=True)
    try:
        max_date = _max_warehouse_date(con)
        cut_dt = date.fromisoformat(max_date) - timedelta(days=30)
        cutoff = cut_dt.isoformat()
        # Actual realized ad performance strictly in (cutoff, max_date]
        act_df = con.execute("""
            SELECT CAST(entity_id AS VARCHAR) AS ad_id,
                   ANY_VALUE(entity_name) AS ad_name,
                   SUM(COALESCE(spend, 0)) AS spend,
                   SUM(COALESCE(purchase_value, 0)) AS rev,
                   COUNT(DISTINCT date) AS days
            FROM meta_daily_insights
            WHERE level = 'ad'
              AND CAST(date AS DATE) > CAST(? AS DATE)
              AND CAST(date AS DATE) <= CAST(? AS DATE)
              AND COALESCE(spend, 0) > 0
            GROUP BY 1
        """, [cutoff, max_date]).fetchdf()
    finally:
        con.close()

    if len(act_df) == 0:
        return {"available": False, "cutoff_date": cutoff, "test_end": max_date, "reason": "no post-cutoff ad data"}

    bt_store = build_vector_store(root, cutoff_date=cutoff, backtest=True, allow_api=False)
    be = bt_store["meta"]["breakeven_roas"]
    base_roas = bt_store["meta"]["baseline_roas"]

    rows = []
    for r in act_df.to_dict("records"):
        aid = str(r["ad_id"])
        act_sp = float(r["spend"])
        act_rv = float(r["rev"])
        act_days = int(r["days"])
        if act_sp < 500 or act_days < 3:
            continue
        act_roas = act_rv / act_sp
        key = ("ad", aid)
        if key not in bt_store["index"]:
            continue
        ent = bt_store["entities"][bt_store["index"][key]]
        if not ent["is_live"] and ent["active_days"] < 5:
            continue

        # Predict 30d ROAS strictly from pre-cutoff state + vector neighbors
        nbr = query_neighbors(bt_store, entity_id=aid, level="ad", space="joint", limit=8)
        coh = nbr["cohort"]
        w_own = min(0.85, ent["active_days"] / (ent["active_days"] + 10.0))
        r_own = ent["recent_roas"] if ent["recent_roas"] > 0 else ent["roas"]
        r_coh = coh.get("weighted_roas") or base_roas
        r_start = w_own * r_own + (1.0 - w_own) * r_coh

        lam_eff = w_own * ent["decay_lambda"] + (1.0 - w_own) * coh.get("weighted_decay_lambda", 0.006)
        b_eff = w_own * ent["elasticity_b"] + (1.0 - w_own) * coh.get("weighted_elasticity_b", 0.78)

        daily_sp_actual = act_sp / max(act_days, 1)
        sp_ratio = max(0.25, min(4.0, daily_sp_actual / max(ent["recent_daily_spend"], 1.0)))
        scale_mult = sp_ratio ** (b_eff - 1.0)
        mid_t = act_days / 2.0
        pred_roas = max(0.05, r_start * scale_mult * math.exp(-lam_eff * mid_t))
        naive_roas = max(0.05, r_own)

        pred_rev = pred_roas * act_sp
        naive_rev = naive_roas * act_sp

        # Direction: did ROAS drop vs trailing r_own?
        actual_tapered = act_roas < 0.90 * r_own
        pred_tapered = pred_roas < 0.90 * r_own

        rows.append({
            "ad_id": aid,
            "ad_name": r["ad_name"],
            "actual_spend": round(act_sp, 2),
            "actual_roas": round(act_roas, 2),
            "pred_roas": round(pred_roas, 2),
            "naive_roas": round(naive_roas, 2),
            "model_abs_err": abs(pred_roas - act_roas) / max(act_roas, 0.5),
            "naive_abs_err": abs(naive_roas - act_roas) / max(act_roas, 0.5),
            "model_rev_err": abs(pred_rev - act_rv) / max(act_rv, 1.0),
            "naive_rev_err": abs(naive_rev - act_rv) / max(act_rv, 1.0),
            "taper_hit": actual_tapered == pred_tapered,
            "profit_hit": (act_roas >= be) == (pred_roas >= be),
        })

    if not rows:
        return {"available": False, "cutoff_date": cutoff, "test_end": max_date, "reason": "insufficient overlapping live ads"}

    rows.sort(key=lambda x: -x["actual_spend"])
    model_mape = float(np.median([x["model_abs_err"] for x in rows]))
    naive_mape = float(np.median([x["naive_abs_err"] for x in rows]))
    tot_act_rv = sum(x["actual_spend"] * x["actual_roas"] for x in rows)
    tot_pred_rv = sum(x["actual_spend"] * x["pred_roas"] for x in rows)
    tot_naive_rv = sum(x["actual_spend"] * x["naive_roas"] for x in rows)
    agg_model_err = abs(tot_pred_rv - tot_act_rv) / max(tot_act_rv, 1.0)
    agg_naive_err = abs(tot_naive_rv - tot_act_rv) / max(tot_act_rv, 1.0)

    return {
        "available": True,
        "cutoff_date": cutoff,
        "test_end": max_date,
        "n_evaluated_ads": len(rows),
        "model_median_roas_error": round(model_mape, 3),
        "naive_median_roas_error": round(naive_mape, 3),
        "agg_revenue_error": round(agg_model_err, 3),
        "naive_agg_revenue_error": round(agg_naive_err, 3),
        "beats_naive": bool(model_mape <= naive_mape or agg_model_err <= agg_naive_err),
        "taper_hit_rate": round(sum(1 for x in rows if x["taper_hit"]) / len(rows), 3),
        "profit_direction_hit_rate": round(sum(1 for x in rows if x["profit_hit"]) / len(rows), 3),
        "samples": rows[:8],
    }
