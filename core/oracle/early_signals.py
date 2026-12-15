"""Early signals: which first-days numbers of a new ad go with its later ROAS, POAS, profit or revenue
(docs/prds/22-PRD-EARLY-SIGNALS.md).

For every ad that has spent:
  early window   = its first N calendar days from the first day with spend (N = 3, 5 or 7)
  outcome window = the next H days after the early window (H = 14 or 28); never overlaps the early window

Features are built from early-window SUMS (never averages of daily ratios). A ratio with a zero denominator is
missing for that ad, not 0. The stats are pure numpy: weighted least squares, slope p-values from the
t-distribution (regularized incomplete beta), 5-fold cross-validated R-squared with one fixed set of folds,
VIF, Spearman, an exhaustive search over all 1-, 2- and 3-feature sets, and quartile thresholds.

Read only: the brand warehouse (and the landing files for video plays, watch time and how far plays got). Writes only
outputs/oracle/early_signals/. No pulls, no AI.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from core.engine import currency as _cur

WINDOWS = (3, 5, 7)
HORIZONS = (14, 28)
MIN_ADS = 25            # a segment needs this many qualifying ads to be fitted
FOLDS = 5
SEED = 22               # the folds are the same on every run and for every feature set
CORR_SKIP = 0.85        # sets with two members correlated above this are skipped (they say the same thing)
COVERAGE = 0.70         # a feature is used in a segment only if this share of its ads have it
GAIN = 0.02             # a bigger set must beat the best smaller set's CV R2 by this much to win the headline
WEIGHT_CAP_Q = 0.95     # spend weights are capped at this quantile so a few huge ads do not decide the fit
WINSOR_Q = 0.01         # transformed features are clipped at the 1st and 99th percentile of the segment

# id, label, adjective-noun used in sentences ("a video ad"), plural ("video ads")
SEGMENTS: tuple[tuple[str, str, str, str], ...] = (
    ("all", "All ads", "an ad", "ads"),
    ("video", "Video ads", "a video ad", "video ads"),
    ("static", "Static image ads", "a static image ad", "static image ads"),
    ("carousel", "Carousel ads", "a carousel ad", "carousel ads"),
    ("catalog", "Catalog (DPA) ads", "a catalog ad", "catalog ads"),
    ("dynamic", "Dynamic creative ads", "a dynamic creative ad", "dynamic creative ads"),
)
SEG = {s[0]: s for s in SEGMENTS}
SEG_ADJ = {"all": "", "video": "video", "static": "static image", "carousel": "carousel", "catalog": "catalog",
           "dynamic": "dynamic creative"}

# what is judged: one ad, one ad set or one campaign, each from its own first day with spend
LEVELS: dict[str, tuple[str, str, str]] = {"ad": ("Ads", "ad", "ads"), "adset": ("Ad sets", "ad set", "ad sets"),
                                           "campaign": ("Campaigns", "campaign", "campaigns")}
SCHEMA = 4              # bump when the payload changes, so saved answers from an older build are not served


def seg_words(seg: str, level: str = "ad") -> tuple[str, str]:
    """('a video ad set', 'video ad sets') for a segment and a level."""
    adj = SEG_ADJ[seg]
    one, many = LEVELS[level][1], LEVELS[level][2]
    noun = f"{adj} {one}".strip()
    return (("an " if noun[0] in "aeiou" else "a ") + noun), f"{adj} {many}".strip()

# id: (label, note, phrase for "explain X% of which ads ...", noun for "no early number predicts ...", needs BE)
TARGETS: dict[str, tuple[str, str, str, str, bool]] = {
    "roas": ("ROAS", "Meta purchase value / spend in the outcome window. Fitted as log(ROAS + 0.1), weighted by "
             "outcome spend.", "earn a higher ROAS", "ROAS", False),
    "poas": ("POAS", "Gross profit / ad spend = ROAS / break-even ROAS. With one margin per brand, POAS ranks ads "
             "exactly like ROAS.", "earn a higher POAS", "POAS", True),
    "profit": ("Profit after ads", "Purchase value / break-even ROAS - spend, in the outcome window. Fitted on a "
               "signed log, unweighted: bigger ads make or lose more.", "make more profit after ads",
               "profit after ads", True),
    "revenue": ("Revenue", "Meta purchase value in the outcome window. Fitted as log(1 + revenue), unweighted.",
                "bring in more revenue", "revenue", False),
    "purchases": ("Purchases", "Meta purchases in the outcome window. Fitted as log(1 + purchases), unweighted.",
                  "get more purchases", "purchases", False),
    "beat_be": ("Beat break-even", "Did the outcome window's ROAS reach break-even ROAS? Fitted as a yes/no "
                "(linear probability), weighted by outcome spend.", "beat break-even ROAS",
                "beating break-even", True),
}

# id, label, unit, transform ("log": log(x [+ offset if zeros]), "lin": as is), scope ("all" | "video"), control
FEATURES: tuple[tuple[str, str, str, str, str, bool], ...] = (
    ("ctr", "Click-through rate", "pct", "log", "all", False),
    ("cpm", "Cost per 1,000 views", "inr", "log", "all", False),
    ("cpc", "Cost per click", "inr", "log", "all", False),
    ("lpv_rate", "Clicks that loaded the page", "pct", "lin", "all", False),
    ("cost_per_lpv", "Cost per page view", "inr", "log", "all", False),
    ("atc_rate", "Page views that added to cart", "pct", "log", "all", False),
    ("cost_per_atc", "Cost per add to cart", "inr", "log", "all", False),
    ("atc_per_1k", "Adds to cart per 1,000 views", "n", "log", "all", False),
    ("ic_rate", "Carts that started checkout", "pct", "lin", "all", False),
    ("cost_per_ic", "Cost per checkout started", "inr", "log", "all", False),
    ("frequency", "Times each person saw it", "x", "log", "all", False),
    ("early_roas", "ROAS in the early window", "x", "log", "all", False),
    ("hook_rate", "Hook rate (video plays per view)", "pct", "log", "video", False),
    ("hold_rate", "ThruPlays per view", "pct", "log", "video", False),
    ("hold_of_hooked", "Plays that became ThruPlays", "pct", "lin", "video", False),
    ("avg_watch_s", "Average watch time (seconds)", "s", "log", "video", False),
    ("p25_rate", "Watched 25% of video", "pct", "lin", "video", False),
    ("p50_rate", "Watched 50% of video", "pct", "lin", "video", False),
    ("p75_rate", "Watched 75% of video", "pct", "lin", "video", False),
    ("sale_share", "Share of early days that were sale days", "pct", "lin", "all", True),
)
FEAT = {f[0]: f for f in FEATURES}

# where in the funnel each early number sits; red flags use only the numbers known before any sale
STAGE = {"cpm": "ad", "ctr": "ad", "cpc": "ad", "frequency": "ad", "hook_rate": "video", "hold_rate": "video",
         "hold_of_hooked": "video", "avg_watch_s": "video", "p25_rate": "video", "p50_rate": "video", "p75_rate": "video",
         "lpv_rate": "site", "cost_per_lpv": "site",
         "atc_rate": "site", "cost_per_atc": "site", "atc_per_1k": "site", "ic_rate": "site", "cost_per_ic": "site",
         "early_roas": "sales"}
STAGE_LABEL = {"ad": "Before the click", "video": "Video", "site": "After the click", "sales": "Sales so far"}
FLAG_STAGES = ("ad", "video", "site")
MAX_FLAGS = 4           # at most this many numbers in the red-flag rule
FLAG_OVERLAP = 0.7      # two numbers whose rank correlation is above this say the same thing: keep the stronger
TRAIN_SHARE = 0.7       # the rule is re-built on the oldest 70% of units and checked on the newest 30%
LINK_P = 0.05

_SUMS = ("spend", "impressions", "reach", "link_clicks", "lpv", "atc", "ic", "purchases", "value", "thruplays",
         "video_plays", "v3s", "p25", "p50", "p75")
# How far plays got (Meta's plays that reached 25/50/75% of the video): the warehouse column, its name here, the feature.
DEPTH = (("video_p25", "p25", "p25_rate"), ("video_p50", "p50", "p50_rate"), ("video_p75", "p75", "p75_rate"))
DEPTH_FEATURES = tuple(f for _c, _a, f in DEPTH)
LOW_COMPLETION = "p75_rate"     # always a red flag on video ads when it is in the bottom quarter of the account's ads


# --------------------------------------------------------------------------------------------------- stats

def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (modified Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        de = d * c
        h *= de
        if abs(de - 1.0) < 1e-15:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    bt = math.exp(lbt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_pvalue(t: float, df: float) -> float:
    """Two-sided p-value of a t statistic with df degrees of freedom."""
    if t is None or math.isnan(t) or not (df > 0):
        return float("nan")
    if math.isinf(t):
        return 0.0
    return min(1.0, max(0.0, betainc(df / 2.0, 0.5, df / (df + t * t))))


def _wmean(x: np.ndarray, w: np.ndarray) -> float:
    return float(np.sum(w * x) / np.sum(w))


def _wsd(x: np.ndarray, w: np.ndarray) -> float:
    m = _wmean(x, w)
    return float(math.sqrt(max(0.0, np.sum(w * (x - m) ** 2) / np.sum(w))))


def _solve(G: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Solve G beta = b for one system or a stack; a tiny ridge keeps near-singular systems finite."""
    p = G.shape[-1]
    ridge = 1e-10 * (np.trace(G, axis1=-2, axis2=-1)[..., None, None] / p + 1e-300) * np.eye(p)
    return np.linalg.solve(G + ridge, b[..., None])[..., 0]


def wls(X: np.ndarray, y: np.ndarray, w: np.ndarray) -> dict:
    """Weighted least squares. X holds the intercept column first. Returns coefficients, slope p-values,
    in-sample R2 (weighted) and the residual degrees of freedom."""
    n, p = X.shape
    Xw = X * w[:, None]
    G = Xw.T @ X
    beta = _solve(G, Xw.T @ y)
    e = y - X @ beta
    sse = float(np.sum(w * e * e))
    sst = float(np.sum(w * (y - _wmean(y, w)) ** 2))
    df = n - p
    r2 = 1.0 - sse / sst if sst > 0 else 0.0
    try:
        cov = np.linalg.inv(G) * (sse / df if df > 0 else float("nan"))
        se = np.sqrt(np.maximum(np.diag(cov), 0.0))
    except np.linalg.LinAlgError:
        se = np.full(p, float("nan"))
    with np.errstate(divide="ignore", invalid="ignore"):
        t = beta / se
    pv = np.array([t_pvalue(float(ti), df) for ti in t])
    return {"beta": beta, "se": se, "p": pv, "r2": r2, "df": df, "n": n}


def cv_r2(X: np.ndarray, y: np.ndarray, w: np.ndarray, folds: np.ndarray, k: int = FOLDS) -> float:
    """Pooled out-of-fold R2: 1 - sum w (y - y_hat_oof)^2 / sum w (y - weighted mean)^2."""
    onehot = (folds[:, None] == np.arange(k)[None, :]).astype(float)       # n x k
    Xw = X * w[:, None]
    Gf = np.einsum("nf,ni,nj->fij", onehot, Xw, X)                          # k x p x p
    bf = np.einsum("nf,ni,n->fi", onehot, Xw, y)                            # k x p
    G_train = Gf.sum(0)[None] - Gf
    b_train = bf.sum(0)[None] - bf
    beta = _solve(G_train, b_train)                                         # k x p
    pred = np.einsum("ni,ni->n", X, beta[folds])
    sse = float(np.sum(w * (y - pred) ** 2))
    sst = float(np.sum(w * (y - _wmean(y, w)) ** 2))
    return 1.0 - sse / sst if sst > 0 else float("nan")


def max_vif(Z: np.ndarray, w: np.ndarray) -> float:
    """Largest variance inflation factor among the columns of Z (no intercept column)."""
    k = Z.shape[1]
    if k < 2:
        return 1.0
    out = 1.0
    for j in range(k):
        others = np.column_stack([np.ones(len(Z)), np.delete(Z, j, axis=1)])
        r2 = wls(others, Z[:, j], w)["r2"]
        out = max(out, 1.0 / max(1e-12, 1.0 - r2))
    return out


def rankdata(x: np.ndarray) -> np.ndarray:
    return pd.Series(x).rank(method="average").to_numpy(dtype=float)


def spearman(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 3:
        return float("nan")
    rx, ry = rankdata(x), rankdata(y)
    sx, sy = rx.std(), ry.std()
    if sx == 0 or sy == 0:
        return float("nan")
    return float(np.mean((rx - rx.mean()) * (ry - ry.mean())) / (sx * sy))


def strength(cv: float | None) -> str:
    if cv is None or not math.isfinite(cv):
        return "none"
    cv = round(cv, 2)       # the screen shows whole percents: the word must match the number shown
    return "strong" if cv >= 0.30 else "moderate" if cv >= 0.15 else "weak" if cv >= 0.05 else "none"


def make_folds(n: int, k: int = FOLDS, seed: int = SEED) -> np.ndarray:
    return np.random.default_rng(seed).permutation(n) % k


# ---------------------------------------------------------------------------------------------- data load

def _open(root: Path):
    import duckdb

    from core.memory.warehouse import connect, open_db
    path = Path(root) / "warehouse.duckdb"
    try:
        return open_db(str(path), read_only=True)
    except duckdb.Error:   # e.g. this process already holds the file read-write: connect() reuses that mode
        return connect(path, read_only=True)


def _version(root: Path) -> list:
    out = []
    for rel in ("warehouse.duckdb", "warehouse.duckdb.wal", "meta/insights_ad_daily.csv", "meta/creatives.csv"):
        try:
            st = (Path(root) / rel).stat()
            out.append([st.st_mtime_ns, st.st_size])
        except OSError:
            out.append(None)
    return out


def _cols(con, table: str) -> list[str]:
    return [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='main' AND table_name=?",
        [table]).fetchall()]


def _csv_cols(path: Path) -> list[str]:
    try:
        return list(pd.read_csv(path, nrows=0).columns)
    except (OSError, ValueError):
        return []


_BASE: dict[str, tuple[list, dict]] = {}
_BASE_LOCK = threading.Lock()


def load_base(root: Path) -> dict:
    """Ad-day rows, creatives and promo days, shared between calls while the files are unchanged."""
    root = Path(root)
    key, ver = str(root.resolve()), _version(root)
    with _BASE_LOCK:
        hit = _BASE.get(key)
    if hit is not None and hit[0] == ver:
        return hit[1]
    base = _load_base(root)
    if _version(root) == ver:
        with _BASE_LOCK:
            _BASE[key] = (ver, base)
    return base


def _load_base(root: Path) -> dict:
    if not (root / "warehouse.duckdb").is_file():
        raise FileNotFoundError("No warehouse for this brand yet.")
    con = _open(root)
    try:
        have = set(_cols(con, "meta_daily_insights"))
        if not have:
            raise FileNotFoundError("The warehouse has no Meta daily insights yet.")

        def col(c: str, alias: str | None = None) -> str:
            a = alias or c
            return f"CAST({c} AS DOUBLE) AS {a}" if c in have else f"CAST(NULL AS DOUBLE) AS {a}"

        promo = "COALESCE(is_promo_day, FALSE)" if "is_promo_day" in have else "FALSE"
        ent = "entity_id" if "entity_id" in have else "NULL"
        unit = (f"CAST(CASE WHEN level = 'ad' THEN COALESCE(CAST(ad_id AS VARCHAR), CAST({ent} AS VARCHAR)) "
                f"WHEN level = 'campaign' THEN COALESCE(CAST({ent} AS VARCHAR), CAST(campaign_id AS VARCHAR)) "
                f"ELSE CAST({ent} AS VARCHAR) END AS VARCHAR)")
        adset = "CAST(adset_id AS VARCHAR)" if "adset_id" in have else "CAST(NULL AS VARCHAR)"
        name = "CAST(entity_name AS VARCHAR)" if "entity_name" in have else "CAST(NULL AS VARCHAR)"
        days = con.execute(
            f"""SELECT * FROM (
                SELECT level, {unit} AS unit, CAST(ad_id AS VARCHAR) AS ad_id, {adset} AS adset_id,
                       CAST(campaign_id AS VARCHAR) AS campaign_id, {name} AS entity_name,
                       CAST(date AS DATE) AS date, {col('spend')}, {col('impressions')},
                       {col('reach')}, {col('link_clicks')}, {col('landing_page_views', 'lpv')},
                       {col('add_to_cart', 'atc')}, {col('initiate_checkout', 'ic')}, {col('purchases')},
                       {col('purchase_value', 'value')}, {col('thruplays')}, {col('video_3s_plays', 'v3s')},
                       {', '.join(col(c, a) for c, a, _f in DEPTH)}, {promo} AS promo
                FROM main.meta_daily_insights WHERE level IN ('ad', 'adset', 'campaign')) WHERE unit IS NOT NULL""").df()
        cre = pd.DataFrame(columns=["ad_id", "format", "ad_name", "product_set_id"])
        ccols = set(_cols(con, "meta_creatives"))
        if {"ad_id", "format"} <= ccols:
            sel = ["ad_id", "format"] + [c for c in ("ad_name", "product_set_id") if c in ccols]
            cre = con.execute(f"SELECT {', '.join(sel)} FROM main.meta_creatives").df()
    finally:
        con.close()

    days["date"] = pd.to_datetime(days["date"])
    is_ad = days["level"] == "ad"
    ad_days = days[is_ad].copy()
    ad_days["ad_id"] = ad_days["unit"]
    other = days[~is_ad].copy()
    for c in ("video_plays", "watch_s"):
        ad_days[c] = np.nan
        other[c] = np.nan

    # video plays and average watch time of single ads live only in the landing file; how far plays got lives in both
    # (the warehouse wins). A file pulled before the depth columns were asked for has none: they stay missing, not 0.
    csv = root / "meta" / "insights_ad_daily.csv"
    names = pd.Series(dtype=object)
    cc = _csv_cols(csv)
    if {"date_start", "ad_id"} <= set(cc):
        use = [c for c in ("date_start", "ad_id", "video_plays", "video_3s_plays", "video_avg_watch_time_s",
                           *(c for c, _a, _f in DEPTH), "ad_name") if c in cc]
        v = pd.read_csv(csv, usecols=use, dtype={"ad_id": str, "ad_name": str})
        v["date"] = pd.to_datetime(v["date_start"], errors="coerce")
        if "ad_name" in v:
            names = v.dropna(subset=["ad_name"]).groupby("ad_id")["ad_name"].last()
        vc = [c for c in ("video_plays", "video_3s_plays", "video_avg_watch_time_s", *(c for c, _a, _f in DEPTH))
              if c in v]
        if vc:
            for c in vc:
                v[c] = pd.to_numeric(v[c], errors="coerce")
            g = v.dropna(subset=["date"]).groupby(["ad_id", "date"], as_index=False)[vc].max()
            ad_days = ad_days.drop(columns=["video_plays", "watch_s"]).merge(g, on=["ad_id", "date"], how="left")
            ad_days = ad_days.rename(columns={"video_avg_watch_time_s": "watch_s"})
            if "video_3s_plays" in ad_days:
                ad_days["v3s"] = ad_days["v3s"].where(ad_days["v3s"].notna(), ad_days["video_3s_plays"])
                ad_days = ad_days.drop(columns=["video_3s_plays"])
            for c, a, _f in DEPTH:
                if c in ad_days:
                    ad_days[a] = ad_days[a].where(ad_days[a].notna(), ad_days[c])
                    ad_days = ad_days.drop(columns=[c])
            for c in ("video_plays", "watch_s"):
                if c not in ad_days:
                    ad_days[c] = np.nan
    days = ad_days
    deep = days[days[[a for _c, a, _f in DEPTH]].notna().any(axis=1)]

    # creatives: format (and product set, if the table lacks it) fall back to the landing file
    cfile = root / "meta" / "creatives.csv"
    ccsv = _csv_cols(cfile)
    need_ps = "product_set_id" not in cre.columns
    if (cre.empty or need_ps) and {"ad_id", "format"} <= set(ccsv):
        use = [c for c in ("ad_id", "format", "ad_name", "product_set_id") if c in ccsv]
        f = pd.read_csv(cfile, usecols=use, dtype=str).drop_duplicates("ad_id", keep="last")
        if cre.empty:
            cre = f
        elif "product_set_id" in f:
            cre = cre.merge(f[["ad_id", "product_set_id"]], on="ad_id", how="left")
    for c in ("format", "ad_name", "product_set_id"):
        if c not in cre.columns:
            cre[c] = None
    cre["ad_id"] = cre["ad_id"].astype(str)
    cre = cre.drop_duplicates("ad_id", keep="last").set_index("ad_id")
    if len(names):
        cre = cre.reindex(cre.index.union(names.index))
        cre["ad_name"] = cre["ad_name"].where(cre["ad_name"].notna() & (cre["ad_name"].astype(str) != ""),
                                              names.reindex(cre.index))

    spent = days[days["spend"] > 0]
    promo_days = np.unique(days.loc[days["promo"].astype(bool), "date"].to_numpy(dtype="datetime64[D]"))
    tot = days[["spend", "purchases", "value"]].sum()
    levels = {"ad": days}
    for lv in ("adset", "campaign"):
        x = other[other["level"] == lv].copy()
        if lv == "campaign":
            x["campaign_id"] = x["campaign_id"].where(x["campaign_id"].notna(), x["unit"])
        levels[lv] = x
    nm = other.dropna(subset=["entity_name"])
    unit_names = {lv: nm[nm["level"] == lv].groupby("unit")["entity_name"].last() for lv in ("adset", "campaign")}
    med = {}
    for lv, x in levels.items():
        s = x[x["spend"] > 0]
        med[lv] = float(s.groupby("unit")["spend"].mean().median()) if len(s) else 0.0
    return {
        "days": days,
        "levels": levels,
        "unit_names": unit_names,
        "median_daily_spend_by_level": med,
        "creatives": cre,
        "promo_days": promo_days.astype("int64"),
        "first_day": spent["date"].min() if len(spent) else None,
        "last_day": spent["date"].max() if len(spent) else None,
        "aov": float(tot["value"] / tot["purchases"]) if tot["purchases"] > 0 else None,
        "account_roas": float(tot["value"] / tot["spend"]) if tot["spend"] > 0 else None,
        "median_daily_spend": float(spent.groupby("ad_id")["spend"].mean().median()) if len(spent) else 0.0,
        # first ad day with any 25/50/75% count: None means they were never pulled for this brand
        "depth_since": deep["date"].min() if len(deep) else None,
    }


# ---------------------------------------------------------------------------------------------- dataset

def thresholds(base: dict, be: float | None, level: str = "ad") -> tuple[float, float]:
    """Default min early spend and min outcome spend (PRD 22, "Which ads count")."""
    med = (base.get("median_daily_spend_by_level") or {}).get(level, base.get("median_daily_spend"))
    min_early = max(300.0, 0.2 * (med or 0.0))
    aov = base.get("aov")
    per_order = None
    if aov:
        per_order = aov / be if be else (aov / base["account_roas"] if base.get("account_roas") else None)
    min_out = max(1000.0, per_order or 0.0)
    return round(min_early), round(min_out)


def _ratio(num: np.ndarray, den: np.ndarray, scale: float = 1.0) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        r = num / den * scale
    return np.where((den > 0) & np.isfinite(num), r, np.nan)


def build_ads(base: dict, window: int, horizon: int, level: str = "ad") -> pd.DataFrame:
    """One row per ad (or ad set, or campaign) with spend: first spend day, early and outcome window sums, early
    features, segment facts. An ad set or campaign takes the format of its ad with the most spend."""
    days = base.get("levels", {}).get(level, base["days"]) if level != "ad" else base["days"]
    key = "unit" if "unit" in days else "ad_id"
    spent = days[days["spend"] > 0]
    if spent.empty:
        return pd.DataFrame()
    d0 = spent.groupby(key)["date"].min().rename("d0")
    last = spent.groupby(key)["date"].max()
    camp = days.dropna(subset=["campaign_id"]).groupby(key)["campaign_id"].first()
    x = days.merge(d0, left_on=key, right_index=True, how="inner")
    k = (x["date"] - x["d0"]).dt.days.to_numpy()
    early = x[(k >= 0) & (k < window)]
    out = x[(k >= window) & (k < window + horizon)]

    E = early.groupby(key)[list(_SUMS)].sum(min_count=1)
    ws = early[(early["spend"] > 0) & early["watch_s"].notna()]
    watch = (ws["watch_s"] * ws["spend"]).groupby(ws[key]).sum() / ws.groupby(key)["spend"].sum()
    O = out.groupby(key)[["spend", "purchases", "value"]].sum()

    A = pd.DataFrame(index=d0.index)
    A["d0"] = d0
    A["last_spend_day"] = last.reindex(A.index)
    A["early_days_seen"] = early[early["spend"] > 0].groupby(key)["date"].nunique().reindex(A.index).fillna(0)
    A["campaign_id"] = camp.reindex(A.index)
    for c in _SUMS:
        A["e_" + c] = E[c].reindex(A.index)
    for c in ("spend", "purchases", "value"):
        A["o_" + c] = O[c].reindex(A.index).fillna(0.0)
    A["e_spend"] = A["e_spend"].fillna(0.0)
    A["watch_s"] = watch.reindex(A.index)

    sp, imp = A["e_spend"].to_numpy(float), A["e_impressions"].fillna(0).to_numpy(float)
    clk, lpv = A["e_link_clicks"].fillna(0).to_numpy(float), A["e_lpv"].fillna(0).to_numpy(float)
    atc, ic = A["e_atc"].fillna(0).to_numpy(float), A["e_ic"].fillna(0).to_numpy(float)
    reach = A["e_reach"].fillna(0).to_numpy(float)
    val = A["e_value"].fillna(0).to_numpy(float)
    A["ctr"] = _ratio(clk, imp)
    A["cpm"] = _ratio(sp, imp, 1000.0)
    A["cpc"] = _ratio(sp, clk)
    A["lpv_rate"] = np.minimum(_ratio(lpv, clk), 1.0)   # Meta can count more page views than clicks; a page loads at most once per click
    A["cost_per_lpv"] = _ratio(sp, lpv)
    A["atc_rate"] = _ratio(atc, lpv)
    A["cost_per_atc"] = _ratio(sp, atc)
    A["atc_per_1k"] = _ratio(atc, imp, 1000.0)
    A["ic_rate"] = _ratio(ic, atc)
    A["cost_per_ic"] = _ratio(sp, ic)
    A["frequency"] = _ratio(imp, reach)
    A["early_roas"] = _ratio(val, sp)
    v3s, plays = A["e_v3s"].to_numpy(float), A["e_video_plays"].to_numpy(float)
    hook_num = np.where(np.isfinite(v3s) & (v3s > 0), v3s, plays)          # 3-second views if Meta gave them
    thru = A["e_thruplays"].to_numpy(float)
    A["hook_rate"] = _ratio(hook_num, imp)                                  # NaN plays stay missing
    A["hold_rate"] = _ratio(thru, imp)
    A["hold_of_hooked"] = np.minimum(_ratio(thru, hook_num), 1.0)
    A["avg_watch_s"] = A["watch_s"]
    # "% of the video watched" (PRD 25): of every play started, the share that reached 25/50/75% of the video's length
    # (Meta's video_p25/p50/p75_watched_actions over video plays). With no plays count, 3-second plays stand in. A play
    # of a very short video can reach 25% before it is counted, so a share is capped at 1. With no depth columns pulled
    # the sums are missing, so the shares are missing (never 0).
    play_num = np.where(np.isfinite(plays) & (plays > 0), plays, v3s)
    for _c, a, fid in DEPTH:
        A[fid] = np.minimum(_ratio(A["e_" + a].to_numpy(float), play_num), 1.0)

    pdays = base["promo_days"]
    s = A["d0"].to_numpy(dtype="datetime64[D]").astype("int64")
    A["sale_share"] = (np.searchsorted(pdays, s + window) - np.searchsorted(pdays, s)) / float(window)

    cre = base["creatives"]
    if level == "ad":
        src = pd.Series(A.index, index=A.index)
        A["ad_name"] = cre["ad_name"].reindex(A.index)
    else:   # the member ad with the most spend speaks for the ad set or campaign
        ad = base["days"]
        pcol = "adset_id" if level == "adset" else "campaign_id"
        sp_ad = ad.dropna(subset=[pcol]).groupby([pcol, "ad_id"])["spend"].sum().reset_index()
        top = sp_ad.sort_values("spend").drop_duplicates(pcol, keep="last").set_index(pcol)["ad_id"]
        src = top.reindex(A.index)
        A["ad_name"] = base.get("unit_names", {}).get(level, pd.Series(dtype=object)).reindex(A.index)
    A["format"] = cre["format"].reindex(src.values).fillna("unknown").astype(str).str.lower().to_numpy()
    ps = cre["product_set_id"].reindex(src.values)
    A["has_product_set"] = (ps.notna() & ~ps.astype(str).str.strip().isin(("", "nan", "None", "0"))).to_numpy()
    A.index.name = "ad_id"
    return A.sort_index()


def in_segment(A: pd.DataFrame, seg: str) -> pd.Series:
    f = A["format"]
    if seg == "all":
        return pd.Series(True, index=A.index)
    if seg == "video":
        return f == "video"
    if seg == "static":
        return f == "single_image"
    if seg == "carousel":
        return f == "carousel"
    if seg == "catalog":
        return (f == "catalog_dpa") | A["has_product_set"]
    if seg == "dynamic":
        return f == "dynamic_creative"
    raise ValueError(f"unknown segment {seg}")


def qualify(A: pd.DataFrame, base: dict, window: int, horizon: int, min_early: float, min_out: float,
            campaign_ids: list[str]) -> tuple[pd.DataFrame, dict]:
    """Ads that count, and why the others do not (checked in this order)."""
    excluded: dict[str, int] = {}
    keep = pd.Series(True, index=A.index)
    if campaign_ids:
        m = A["campaign_id"].astype(str).isin(campaign_ids)
        excluded["other_campaign"] = int((~m).sum())
        keep &= m
    last = base["last_day"]
    complete = (last - A["d0"]).dt.days >= window + horizon
    excluded["outcome_window_not_complete"] = int((keep & ~complete).sum())
    keep &= complete
    early_ok = A["e_spend"] >= min_early
    excluded["too_little_early_spend"] = int((keep & ~early_ok).sum())
    keep &= early_ok
    out_ok = A["o_spend"] >= min_out
    excluded["too_little_outcome_spend"] = int((keep & ~out_ok).sum())
    keep &= out_ok
    return A[keep], excluded


def target_values(Q: pd.DataFrame, target: str, be: float | None) -> tuple[np.ndarray, np.ndarray]:
    """(transformed target, fit weights) for the qualifying ads."""
    sp = Q["o_spend"].to_numpy(float)
    val = Q["o_value"].to_numpy(float)
    roas = val / sp
    ones = np.ones(len(Q))
    if target == "roas":
        return np.log(roas + 0.1), _cap(sp)
    if target == "poas":
        return np.log(roas / be + 0.1), _cap(sp)
    if target == "profit":
        p = val / be - sp
        return np.sign(p) * np.log1p(np.abs(p)), ones
    if target == "revenue":
        return np.log1p(val), ones
    if target == "purchases":
        return np.log1p(Q["o_purchases"].to_numpy(float)), ones
    if target == "beat_be":
        return (roas >= be).astype(float), _cap(sp)
    raise ValueError(f"unknown target {target}")


def _cap(w: np.ndarray) -> np.ndarray:
    if len(w) == 0:
        return w
    return np.minimum(w, np.quantile(w, WEIGHT_CAP_Q))


def transform(x: np.ndarray, kind: str) -> np.ndarray:
    """Fit scale of a feature: logs for skewed ones (an offset of half the smallest positive value when zeros
    occur), then clipped at the 1st and 99th percentile. Missing stays missing."""
    z = x.astype(float).copy()
    ok = np.isfinite(z)
    if kind == "log":
        pos = z[ok & (z > 0)]
        if len(pos) == 0:
            return np.full_like(z, np.nan)
        off = 0.5 * pos.min() if np.any(z[ok] <= 0) else 0.0
        z[ok] = np.log(np.maximum(z[ok], 0.0) + off)
    if ok.sum() >= 10:
        lo, hi = np.quantile(z[ok], [WINSOR_Q, 1 - WINSOR_Q])
        z[ok] = np.clip(z[ok], lo, hi)
    return z


# ---------------------------------------------------------------------------------------------- analysis

def _fmt(v: float | None, unit: str) -> str:
    if v is None or not math.isfinite(v):
        return "-"
    if unit == "inr":
        return f"{_cur.sym()}{v:,.0f}" if abs(v) >= 100 else f"{_cur.sym()}{v:,.1f}" if abs(v) >= 10 else f"{_cur.sym()}{v:,.2f}"
    if unit == "pct":
        p = v * 100
        return f"{p:.1f}%" if abs(p) >= 1 else f"{p:.2f}%"
    if unit == "x":
        return f"{v:.2f}"
    if unit == "s":
        return f"{v:.1f} s"
    return f"{v:.1f}" if abs(v) >= 1 else f"{v:.2f}"


def _r(v: float | None, nd: int = 4) -> float | None:
    if v is None:
        return None
    v = float(v)
    return round(v, nd) if math.isfinite(v) else None


def _sig(v: float, unit: str) -> float:
    """Store a threshold at the precision the screen shows."""
    if unit == "inr":
        return round(v, 0 if abs(v) >= 100 else 1 if abs(v) >= 10 else 2)
    if unit == "pct":
        return round(v, 4 if abs(v) >= 0.01 else 5)
    return round(v, 2)


def _lower_first(label: str) -> str:
    return label[0].lower() + label[1:] if len(label) > 1 and label[1].islower() else label


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def analyse(Q: pd.DataFrame, seg: str, target: str, be: float | None, window: int, horizon: int,
            full: bool = True, level: str = "ad") -> dict:
    """Fit one segment. full=False returns only what the compare table needs."""
    n_ads = len(Q)
    noun, plural = seg_words(seg, level)
    if n_ads < MIN_ADS:
        few = (f"No {plural} qualify" if n_ads == 0 else
               f"Only 1 {noun.split(' ', 1)[1]} qualifies" if n_ads == 1 else f"Only {n_ads} {plural} qualify")
        return {"enough": False, "ads": n_ads,
                "headline": {"text": f"{few}; at least {MIN_ADS} are needed.",
                             "features": [], "cv_r2": None, "strength": "none"},
                "singles": [], "combos": {"1": [], "2": [], "3": []}, "watch": [], "scatter": None}

    y, w = target_values(Q, target, be)
    folds = make_folds(n_ads)
    cand, Z, raw = [], [], {}
    for fid, _label, _unit, kind, scope, _ctl in FEATURES:
        if scope == "video" and seg != "video":
            continue
        x = Q[fid].to_numpy(float)
        x = np.where(np.isfinite(x), x, np.nan)
        if np.isfinite(x).mean() < COVERAGE:
            continue
        z = transform(x, kind)
        zz = z[np.isfinite(z)]
        if len(zz) < MIN_ADS or np.std(zz) <= 1e-12:
            continue
        cand.append(fid)
        Z.append(z)
        raw[fid] = x
    Z = np.column_stack(Z) if Z else np.empty((n_ads, 0))
    F = len(cand)

    # pairwise-complete correlation of the fitted features
    corr = np.eye(F)
    for i in range(F):
        for j in range(i + 1, F):
            m = np.isfinite(Z[:, i]) & np.isfinite(Z[:, j])
            if m.sum() > 3 and np.std(Z[m, i]) > 0 and np.std(Z[m, j]) > 0:
                corr[i, j] = corr[j, i] = float(np.corrcoef(Z[m, i], Z[m, j])[0, 1])

    def fit(idx: tuple[int, ...]) -> dict | None:
        k = len(idx)
        m = np.all(np.isfinite(Z[:, list(idx)]), axis=1)
        n = int(m.sum())
        if n < max(15, 5 * (k + 1)):
            return None
        Zs, ys, wsub = Z[m][:, list(idx)], y[m], w[m]
        if np.sum(wsub) <= 0 or np.std(ys) <= 0:
            return None
        X = np.column_stack([np.ones(n), Zs])
        r = wls(X, ys, wsub)
        cv = cv_r2(X, ys, wsub, folds[m])
        sdy = _wsd(ys, wsub)
        terms = []
        for j, fi in enumerate(idx):
            sdx = _wsd(Zs[:, j], wsub)
            terms.append({"feature": cand[fi], "std_coef": _r(r["beta"][j + 1] * sdx / sdy if sdy > 0 else 0.0, 3),
                          "p": _r(r["p"][j + 1], 6)})
        adj = 1.0 - (1.0 - r["r2"]) * (n - 1) / (n - k - 1) if n - k - 1 > 0 else float("nan")
        return {"features": [cand[i] for i in idx], "cv_r2": cv, "r2": r["r2"], "adj_r2": adj, "n": n,
                "max_vif": max_vif(Zs, wsub), "terms": terms, "_beta": r["beta"], "_p": r["p"], "_m": m}

    # singles
    singles = []
    single_fit: dict[str, dict] = {}
    for i, fid in enumerate(cand):
        f = fit((i,))
        if f is None:
            continue
        single_fit[fid] = f
        m = f["_m"]
        label, unit, ctl = FEAT[fid][1], FEAT[fid][2], FEAT[fid][5]
        singles.append({"feature": fid, "label": label, "better": "higher" if f["_beta"][1] > 0 else "lower",
                        "unit": unit, "r2": _r(f["r2"]), "cv_r2": _r(f["cv_r2"]),
                        "spearman": _r(spearman(raw[fid][m], y[m])), "p": _r(f["_p"][1], 6), "n": f["n"],
                        "coef": _r(f["_beta"][1]), "control": ctl})
    singles.sort(key=lambda s: -(s["cv_r2"] if s["cv_r2"] is not None else -9))

    # exhaustive 1-, 2- and 3-feature sets on the same folds
    combos: dict[str, list] = {"1": [], "2": [], "3": []}
    for size in (1, 2, 3):
        rows = []
        for idx in combinations(range(F), size):
            if size > 1 and any(abs(corr[a, b]) > CORR_SKIP for a, b in combinations(idx, 2)):
                continue
            f = single_fit.get(cand[idx[0]]) if size == 1 else fit(idx)
            if f is None or not math.isfinite(f["cv_r2"]):
                continue
            rows.append(f)
        rows.sort(key=lambda r: -r["cv_r2"])
        combos[str(size)] = [{"features": r["features"], "cv_r2": _r(r["cv_r2"]), "r2": _r(r["r2"]),
                              "adj_r2": _r(r["adj_r2"]), "n": r["n"], "max_vif": _r(r["max_vif"], 3),
                              "terms": r["terms"]} for r in rows[:5]]

    # headline: a bigger set wins only if it beats the best smaller one by GAIN
    best = None
    for size in ("1", "2", "3"):
        top = combos[size][0] if combos[size] else None
        if top is None:
            continue
        if best is None or top["cv_r2"] >= best["cv_r2"] + GAIN:
            best = top
    headline = _headline(best, seg, target, window, horizon, n_ads, level)

    best_single = next((s for s in singles if not s["control"]), None)
    res = {"enough": True, "ads": n_ads, "headline": headline, "best": best,
           "best_single": best_single}
    if not full:
        return res

    # what to watch: the top 3 single signals (not controls) that explain anything out of sample
    roas_out = (Q["o_value"] / Q["o_spend"]).to_numpy(float)
    beat = roas_out >= be if be else None
    watch = []
    for s in [s for s in singles if not s["control"] and (s["cv_r2"] or 0) > 0][:3]:
        watch.append(_watch(s, raw[s["feature"]], roas_out, beat, window))

    top_feat = watch[0]["feature"] if watch else (best_single["feature"] if best_single else None)
    scatter = None
    if top_feat:
        x = raw[top_feat]
        m = np.isfinite(x)
        names = Q["ad_name"]
        pts = []
        for i in np.flatnonzero(m):
            nm = names.iloc[i]
            pts.append({"ad_id": str(Q.index[i]), "ad_name": str(nm) if isinstance(nm, str) and nm else str(Q.index[i]),
                        "x": _r(x[i], 6), "y": _r(roas_out[i], 4), "spend": _r(Q["o_spend"].iloc[i], 0),
                        "beat_be": bool(beat[i]) if beat is not None else None})
        scatter = {"feature": top_feat, "label": FEAT[top_feat][1], "unit": FEAT[top_feat][2], "points": pts}

    res.update({"singles": singles, "combos": combos, "watch": watch, "scatter": scatter})
    return res


def _headline(best: dict | None, seg: str, target: str, window: int, horizon: int, n_ads: int,
              level: str = "ad") -> dict:
    noun, plural = seg_words(seg, level)
    tlabel, _, phrase, tnoun, _ = TARGETS[target]
    if best is None:
        return {"text": f"No early number could be fitted for these {n_ads} {plural}.", "features": [],
                "controls": [], "set": [], "cv_r2": None, "strength": "none"}
    cv = best["cv_r2"]
    feats = best["features"]
    signals = [f for f in feats if not FEAT[f][5]]
    controls = [f for f in feats if FEAT[f][5]]
    st = strength(cv)
    pct = max(0, round(cv * 100))
    if st == "none":
        text = (f"No early number reliably predicts {tnoun} over the next {horizon} days for {plural}: the best "
                f"{'signal explains' if len(feats) == 1 else 'set explains'} only {pct}% of the difference "
                f"between ads.")
        return {"text": text, "features": [], "controls": [], "set": feats, "cv_r2": _r(cv), "strength": st}
    if not signals:
        text = (f"For {plural}, the share of sale days in the first {window} days explains {pct}% of which ads "
                f"{phrase} over the next {horizon} days; no ad number adds to it.")
        return {"text": text, "features": [], "controls": controls, "set": feats, "cv_r2": _r(cv), "strength": st}
    words = _join([_lower_first(FEAT[f][1]) for f in signals])
    extra = " (allowing for sale days)" if controls else ""
    if len(feats) == 1:
        tail = f"On its own it explains {pct}% of which ads {phrase} over the next {horizon} days."
    else:
        tail = f"Together they explain {pct}% of which ads {phrase} over the next {horizon} days."
    text = f"In the first {window} days of {noun}, watch {words}{extra}. {tail}"
    return {"text": text, "features": signals, "controls": controls, "set": feats, "cv_r2": _r(cv), "strength": st}


def _watch(s: dict, x: np.ndarray, roas_out: np.ndarray, beat: np.ndarray | None, window: int) -> dict:
    fid, label, unit, better = s["feature"], s["label"], s["unit"], s["better"]
    m = np.isfinite(x)
    xs, rs = x[m], roas_out[m]
    bs = beat[m] if beat is not None else None
    e1, e2, e3 = (float(v) for v in np.quantile(xs, [0.25, 0.5, 0.75]))
    q = 1 + (xs > e1).astype(int) + (xs > e2).astype(int) + (xs > e3).astype(int)
    quart = []
    for qi in (1, 2, 3, 4):
        mm = q == qi
        if not mm.any():
            quart.append({"q": qi, "lo": None, "hi": None, "ads": 0, "median_outcome_roas": None,
                          "beat_be_share": None})
            continue
        quart.append({"q": qi, "lo": _r(xs[mm].min(), 6), "hi": _r(xs[mm].max(), 6), "ads": int(mm.sum()),
                      "median_outcome_roas": _r(float(np.median(rs[mm])), 2),
                      "beat_be_share": _r(float(bs[mm].mean()), 3) if bs is not None else None})
    low, high = quart[0], quart[3]
    lo_edge, hi_edge = _sig(e1, unit), _sig(e3, unit)
    if better == "lower":
        good, bad = low, high
        good_txt, bad_txt = f"{_fmt(lo_edge, unit)} or less", f"above {_fmt(hi_edge, unit)}"
    else:
        good, bad = high, low
        good_txt, bad_txt = f"above {_fmt(hi_edge, unit)}", f"{_fmt(lo_edge, unit)} or less"
    lead = f"{label} {'of ' if better == 'lower' else ''}{good_txt} in the first {window} days"
    if good["beat_be_share"] is not None and bad["beat_be_share"] is not None:
        line = (f"{lead}: {round(good['beat_be_share'] * 100)}% of these ads beat break-even later, against "
                f"{round(bad['beat_be_share'] * 100)}% {_at(bad_txt)}.")
    else:
        line = (f"{lead}: these ads had a median ROAS of {good['median_outcome_roas']:.2f} later, against "
                f"{bad['median_outcome_roas']:.2f} {_at(bad_txt)}.")
    return {"feature": fid, "label": label, "better": better, "unit": unit,
            "good_below": lo_edge if better == "lower" else None,
            "bad_above": hi_edge if better == "lower" else None,
            "good_above": hi_edge if better == "higher" else None,
            "bad_below": lo_edge if better == "higher" else None,
            "line": line, "quartiles": quart}


def _at(txt: str) -> str:
    """'above X' reads as is; 'X or less' needs 'at'."""
    return txt if txt.startswith("above") else f"at {txt}"


# ---------------------------------------------------------------------------------------------- basic view
# Plain rank correlations, quarter splits, a red-flag rule from the strongest numbers known before any sale, and a
# check of units that started in the last few days. No fitting, no "share explained".

# id: (unit of the outcome, more of it, less of it)
OUTCOME_WORDS = {
    "roas": ("x", "earn a higher ROAS", "earn a lower ROAS"), "poas": ("x", "earn a higher POAS", "earn a lower POAS"),
    "profit": ("inr", "make more profit after ads", "make less profit after ads"),
    "revenue": ("inr", "bring in more revenue", "bring in less revenue"),
    "purchases": ("n", "get more purchases", "get fewer purchases"),
    "beat_be": ("pct", "beat break-even more often", "beat break-even less often"),
}
# id: (with more of it, with less of it), for "ads with ... tend to ..."
PHRASE = {
    "ctr": ("a higher click-through rate", "a lower click-through rate"),
    "cpm": ("a higher CPM (cost per 1,000 views)", "a lower CPM (cost per 1,000 views)"),
    "cpc": ("a higher cost per click", "a lower cost per click"),
    "lpv_rate": ("more clicks loading the page", "fewer clicks loading the page"),
    "cost_per_lpv": ("a higher cost per page view", "a lower cost per page view"),
    "atc_rate": ("more page views adding to cart", "fewer page views adding to cart"),
    "cost_per_atc": ("a higher cost per add to cart", "a lower cost per add to cart"),
    "atc_per_1k": ("more adds to cart per 1,000 views", "fewer adds to cart per 1,000 views"),
    "ic_rate": ("more carts starting checkout", "fewer carts starting checkout"),
    "cost_per_ic": ("a higher cost per checkout started", "a lower cost per checkout started"),
    "frequency": ("people seeing it more often", "people seeing it less often"),
    "early_roas": ("a higher ROAS in the first days", "a lower ROAS in the first days"),
    "hook_rate": ("a higher hook rate", "a lower hook rate"),
    "hold_rate": ("more ThruPlays per view", "fewer ThruPlays per view"),
    "hold_of_hooked": ("more plays turning into ThruPlays", "fewer plays turning into ThruPlays"),
    "avg_watch_s": ("a longer average watch time", "a shorter average watch time"),
    "p25_rate": ("more plays watched to 25%", "fewer plays watched to 25%"),
    "p50_rate": ("more plays watched to 50%", "fewer plays watched to 50%"),
    "p75_rate": ("more plays watched to 75%", "fewer plays watched to 75%"),
}
# a cost that goes UP with a better result, or a rate that goes DOWN with it, surprises people: say why it can happen
SURPRISE = {
    "cpm": "Pricier views often mean a warmer or narrower audience (retargeting, past buyers, lookalikes) that buys more.",
    "cpc": "Pricier clicks often come from a warmer or narrower audience that buys more.",
    "cost_per_lpv": "Pricier page views often come from a warmer or narrower audience that buys more.",
    "cost_per_atc": "Pricier adds to cart can come from higher-priced products or a warmer audience.",
    "cost_per_ic": "Pricier checkouts can come from higher-priced products or a warmer audience.",
    "frequency": "People seeing it more often goes with a better result here; that is common when a small, warm audience "
                 "(retargeting, past buyers) sees the ad again.",
}


def outcome(Q: pd.DataFrame, target: str, be: float | None) -> np.ndarray:
    """The later result on its own scale (no logs): what the rank correlation is taken against."""
    sp = Q["o_spend"].to_numpy(float)
    val = Q["o_value"].to_numpy(float)
    roas = val / sp
    if target == "roas":
        return roas
    if target == "poas":
        return roas / be
    if target == "profit":
        return val / be - sp
    if target == "revenue":
        return val
    if target == "purchases":
        return Q["o_purchases"].to_numpy(float)
    if target == "beat_be":
        return (roas >= be).astype(float)
    raise ValueError(f"unknown target {target}")


def rho_p(r: float, n: int) -> float:
    """Two-sided p-value of a rank correlation (t approximation)."""
    if not math.isfinite(r) or n < 4:
        return float("nan")
    if abs(r) >= 1:
        return 0.0
    return t_pvalue(r * math.sqrt((n - 2) / (1 - r * r)), n - 2)


def link_word(r: float | None, p: float | None) -> str:
    """strong / moderate / weak / none, from the size of a rank correlation that is unlikely to be chance."""
    if r is None or p is None or not math.isfinite(r) or not math.isfinite(p) or p >= LINK_P:
        return "none"
    a = round(abs(r), 2)        # the screen shows two decimals: the word must match the number shown
    return "strong" if a >= 0.4 else "moderate" if a >= 0.25 else "weak" if a >= 0.1 else "none"


def _features_for(seg: str) -> list[str]:
    return [f[0] for f in FEATURES if not f[5] and (f[4] != "video" or seg == "video")]


def _good(Q: pd.DataFrame, y: np.ndarray, target: str, be: float | None, typical: float) -> np.ndarray:
    if target == "beat_be":
        return y >= 1.0
    return y > typical


def _corr_row(fid: str, x: np.ndarray, y: np.ndarray, good: np.ndarray, roas: np.ndarray, beat: np.ndarray | None,
              target: str, window: int, typical_txt: str) -> dict | None:
    m = np.isfinite(x) & np.isfinite(y)
    n = int(m.sum())
    if n < MIN_ADS or np.std(x[m]) <= 1e-12:
        return None
    r = spearman(x[m], y[m])
    if not math.isfinite(r):
        return None
    p = rho_p(r, n)
    word = link_word(r, p)
    label, unit = FEAT[fid][1], FEAT[fid][2]
    better = "higher" if r > 0 else "lower"
    xs, gs, rs, ys = x[m], good[m], roas[m], y[m]
    bs = beat[m] if beat is not None else None
    e1, e2, e3 = (float(v) for v in np.quantile(xs, [0.25, 0.5, 0.75]))
    q = 1 + (xs > e1).astype(int) + (xs > e2).astype(int) + (xs > e3).astype(int)
    quart = []
    for qi in (1, 2, 3, 4):
        mm = q == qi
        if not mm.any():
            quart.append({"q": qi, "lo": None, "hi": None, "ads": 0, "good_share": None, "median_outcome": None,
                          "median_roas": None, "beat_be_share": None})
            continue
        quart.append({"q": qi, "lo": _r(xs[mm].min(), 6), "hi": _r(xs[mm].max(), 6), "ads": int(mm.sum()),
                      "good_share": _r(float(gs[mm].mean()), 3), "median_outcome": _r(float(np.median(ys[mm])), 4),
                      "median_roas": _r(float(np.median(rs[mm])), 2),
                      "beat_be_share": _r(float(bs[mm].mean()), 3) if bs is not None else None})
    lo_edge, hi_edge = _sig(e1, unit), _sig(e3, unit)
    low_txt, high_txt = f"{_fmt(lo_edge, unit)} or less", f"above {_fmt(hi_edge, unit)}"
    bad_q, good_q = (quart[0], quart[3]) if better == "higher" else (quart[3], quart[0])
    bad_txt, good_txt = (low_txt, high_txt) if better == "higher" else (high_txt, low_txt)
    more, less = OUTCOME_WORDS[target][1], OUTCOME_WORDS[target][2]
    lab = _lower_first(label)
    def pct(v):
        return "-" if v is None else f"{round(v * 100)}%"
    hi, _lo = PHRASE.get(fid, (f"a higher {lab}", f"a lower {lab}"))
    if word == "none":
        line = (f"No clear link: {lab} in the first {window} days says little about the result later "
                f"(rank correlation {r:+.2f}).")
    else:
        line = (f"Those with {hi} tend to {more if r > 0 else less} later ({word} link, {r:+.2f}). "
                f"Of the quarter {_at(bad_txt)}, {pct(bad_q['good_share'])} {typical_txt}; "
                f"of the quarter {_at(good_txt)}, {pct(good_q['good_share'])}.")
    is_cost = unit == "inr" or fid == "frequency"
    surprise = SURPRISE.get(fid) if word != "none" and ((is_cost and r > 0) or (not is_cost and r < 0)) else None
    if surprise is None and word != "none" and not is_cost and r < 0:
        surprise = "This rate goes DOWN as the result goes up here; read it with care."
    return {"feature": fid, "label": label, "stage": STAGE.get(fid, "ad"),
            "stage_label": STAGE_LABEL[STAGE.get(fid, "ad")], "unit": unit, "rho": _r(r, 3), "p": _r(p, 6), "n": n,
            "better": better, "link": word, "line": line, "surprise": surprise,
            "bad_edge": lo_edge if better == "higher" else hi_edge,
            "bad_side": "below" if better == "higher" else "above",
            "quartiles": quart}


def _low_completion(Q: pd.DataFrame, y: np.ndarray, seg: str) -> tuple | None:
    """The fixed red flag on video ads: plays watched to 75% in the bottom quarter of the account's video ads (the
    units being judged), whatever its link with the result. None when too few units have it (not pulled yet)."""
    if LOW_COMPLETION not in _features_for(seg):
        return None
    x = Q[LOW_COMPLETION].to_numpy(float)
    ok = np.isfinite(x)
    if ok.sum() < MIN_ADS or np.std(x[ok]) <= 1e-12:
        return None
    m = ok & np.isfinite(y)
    r = spearman(x[m], y[m]) if m.sum() >= 4 else float("nan")
    return (None, LOW_COMPLETION, r, x)


def flag_rule(Q: pd.DataFrame, y: np.ndarray, seg: str) -> list[dict]:
    """Up to MAX_FLAGS numbers known before any sale, strongest rank link first, that do not repeat each other.
    The red-flag cut-off is the worst quarter's edge. On video ads, plays watched to 75% always takes one of the
    places (bottom quarter of the account's video ads), and a number that repeats it is skipped like any other."""
    fixed = _low_completion(Q, y, seg)
    cand = []
    for fid in _features_for(seg):
        if STAGE.get(fid) not in FLAG_STAGES or (fixed and fid == LOW_COMPLETION):
            continue
        x = Q[fid].to_numpy(float)
        m = np.isfinite(x) & np.isfinite(y)
        if m.sum() < MIN_ADS or np.std(x[m]) <= 1e-12:
            continue
        r = spearman(x[m], y[m])
        if link_word(r, rho_p(r, int(m.sum()))) == "none":
            continue
        cand.append((abs(r), fid, r, x))
    cand.sort(key=lambda c: -c[0])
    picked: list[tuple] = [fixed] if fixed else []
    for c in cand:
        if len(picked) >= MAX_FLAGS:
            break
        overlap = False
        for o in picked:
            m = np.isfinite(c[3]) & np.isfinite(o[3])
            if m.sum() > 10 and abs(spearman(c[3][m], o[3][m])) > FLAG_OVERLAP:
                overlap = True
                break
        if not overlap:
            picked.append(c)
    if fixed:   # strongest-link order on the screen; the fixed one goes last
        picked = picked[1:] + picked[:1]
    rule = []
    for a, fid, r, x in picked:
        xs = x[np.isfinite(x)]
        unit = FEAT[fid][2]
        if a is None:   # the fixed low-completion flag: always the bottom quarter
            rule.append({"feature": fid, "label": FEAT[fid][1], "unit": unit, "better": "higher", "side": "below",
                         "cut": _sig(float(np.quantile(xs, 0.25)), unit), "rho": _r(r, 3), "fixed": True})
        elif r > 0:
            rule.append({"feature": fid, "label": FEAT[fid][1], "unit": unit, "better": "higher", "side": "below",
                         "cut": _sig(float(np.quantile(xs, 0.25)), unit), "rho": _r(r, 3)})
        else:
            rule.append({"feature": fid, "label": FEAT[fid][1], "unit": unit, "better": "lower", "side": "above",
                         "cut": _sig(float(np.quantile(xs, 0.75)), unit), "rho": _r(r, 3)})
    for f in rule:
        f["text"] = (f"{f['label']} {_fmt(f['cut'], f['unit'])} or less" if f["side"] == "below"
                     else f"{f['label']} above {_fmt(f['cut'], f['unit'])}")
        if f.get("fixed"):
            f["text"] += " (bottom quarter, always checked)"
    return rule


def count_flags(Q: pd.DataFrame, rule: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """(red flags, numbers that could be checked) per unit. A missing number is not a flag."""
    flags = np.zeros(len(Q), dtype=int)
    seen = np.zeros(len(Q), dtype=int)
    for f in rule:
        x = Q[f["feature"]].to_numpy(float)
        ok = np.isfinite(x)
        seen += ok
        bad = (x <= f["cut"]) if f["side"] == "below" else (x > f["cut"])
        flags += (ok & bad).astype(int)
    return flags, seen


def _buckets(flags: np.ndarray, good: np.ndarray, roas: np.ndarray, beat: np.ndarray | None, k: int) -> list[dict]:
    top = min(3, k)
    out = []
    for b in range(top + 1):
        m = flags == b if b < top else flags >= b
        if not m.any():
            out.append({"flags": b, "plus": b == top and k > top, "ads": 0, "good_share": None, "median_roas": None,
                        "beat_be_share": None})
            continue
        out.append({"flags": b, "plus": b == top and k > top, "ads": int(m.sum()),
                    "good_share": _r(float(good[m].mean()), 3), "median_roas": _r(float(np.median(roas[m])), 2),
                    "beat_be_share": _r(float(beat[m].mean()), 3) if beat is not None else None})
    return out


def _flag_split(buckets: list[dict]) -> tuple[int, int, float, float, int] | None:
    """(flags threshold f, units with f or more, their good share, good share with none, highest bucket)."""
    if not buckets or not buckets[0]["ads"] or buckets[0]["good_share"] is None:
        return None
    k = buckets[-1]["flags"]            # the highest bucket (it may hold "3 or more")

    def agg(f: int) -> tuple[int, float]:
        bs = [b for b in buckets if b["flags"] >= f and b["ads"]]
        n = sum(b["ads"] for b in bs)
        return n, (sum((b["good_share"] or 0) * b["ads"] for b in bs) / n if n else 0.0)

    f = 2 if k >= 2 and agg(2)[0] >= 5 else 1
    n, g = agg(f)
    if n < 5:
        return None
    return f, n, g, float(buckets[0]["good_share"]), k


def _flag_line(buckets: list[dict], typical_txt: str, prefix: str = "") -> str | None:
    """'<prefix>2 or more red flags: 21% <typical_txt>, against 64% with none.'"""
    sp = _flag_split(buckets)
    if sp is None:
        return None
    f, _n, g, g0, k = sp
    many = f"{f} or more red flags" if k > f else ("a red flag" if f == 1 else f"{f} red flags")
    return f"{prefix}{many}: {round(g * 100)}% {typical_txt}, against {round(g0 * 100)}% with none."


def basic(Q: pd.DataFrame, A: pd.DataFrame, base: dict, seg: str, target: str, be: float | None, window: int,
          horizon: int, level: str, min_early: float, campaign_ids: list[str]) -> dict:
    """The Basic view of one segment."""
    noun, plural = seg_words(seg, level)
    unit_word = LEVELS[level][2]
    ounit = OUTCOME_WORDS[target][0]
    n = len(Q)
    tinfo = {"label": TARGETS[target][0], "unit": ounit, "typical": None,
             "good": "beat break-even" if target == "beat_be" else "ended above the typical one"}
    empty = {"enough": False, "units": n, "target": tinfo, "correlations": [], "flags": None, "new": None,
             "dots": None}
    if n < MIN_ADS:
        few = (f"No {plural} qualify" if n == 0 else
               f"Only 1 {noun.split(' ', 1)[1]} qualifies" if n == 1 else f"Only {n} {plural} qualify")
        empty["headline"] = {"text": f"{few}; at least {MIN_ADS} are needed.", "strength": "none", "features": []}
        return empty

    y = outcome(Q, target, be)
    roas = (Q["o_value"] / Q["o_spend"]).to_numpy(float)
    beat = (roas >= be) if be else None
    typical = float(np.median(y)) if target != "beat_be" else None
    tinfo["typical"] = _r(typical, 4) if typical is not None else None
    good = _good(Q, y, target, be, typical if typical is not None else 0.0)
    typical_txt = ("beat break-even later" if target == "beat_be"
                   else f"ended above the typical {LEVELS[level][1]} later")

    rows = []
    for fid in _features_for(seg):
        r = _corr_row(fid, Q[fid].to_numpy(float), y, good, roas, beat, target, window, typical_txt)
        if r:
            rows.append(r)
    rows.sort(key=lambda r: (r["link"] == "none", -abs(r["rho"] or 0)))

    # the red-flag rule on every unit, and the same recipe re-built on the oldest 70% and checked on the newest 30%
    rule = flag_rule(Q, y, seg)
    flags = None
    if rule:
        fl, seen = count_flags(Q, rule)
        bk = _buckets(fl, good, roas, beat, len(rule))
        order = np.argsort(Q["d0"].to_numpy(), kind="stable")
        cut = int(len(Q) * TRAIN_SHARE)
        tr, te = Q.iloc[order[:cut]], Q.iloc[order[cut:]]
        check = None
        if len(te) >= 20 and len(tr) >= MIN_ADS:
            ytr = outcome(tr, target, be)
            rule_tr = flag_rule(tr, ytr, seg)
            if rule_tr:
                yte = outcome(te, target, be)
                typ_tr = float(np.median(ytr)) if target != "beat_be" else 0.0
                gte = _good(te, yte, target, be, typ_tr)
                rte = (te["o_value"] / te["o_spend"]).to_numpy(float)
                fte, _ = count_flags(te, rule_tr)
                bte = _buckets(fte, gte, rte, (rte >= be) if be else None, len(rule_tr))
                sp = _flag_split(bte)
                gap = (sp[3] - sp[2]) if sp else None
                check = {"train": int(len(tr)), "test": int(len(te)), "gap": _r(gap, 3),
                         "held": bool(gap is not None and gap >= 0.10),
                         "from": str(te["d0"].min().date()), "to": str(te["d0"].max().date()),
                         "rule": [f["feature"] for f in rule_tr], "buckets": bte,
                         "line": _flag_line(bte, typical_txt,
                                            f"Checked on the newest {len(te)} {unit_word}, with the rule built only on "
                                            f"the older {len(tr)}: ")}
        flags = {"rule": rule, "buckets": bk, "line": _flag_line(bk, typical_txt, f"{plural[0].upper()}{plural[1:]} with "),
                 "check": check}

    # the headline: the clearest numbers known before any sale, then the red-flag rule
    pre = [r for r in rows if r["link"] != "none" and r["stage"] in FLAG_STAGES][:3]
    strongest = next((r for r in rows if r["link"] != "none"), None)
    if pre:
        parts = [f"{PHRASE.get(r['feature'], ('more ' + r['label'], 'less ' + r['label']))[0 if r['rho'] > 0 else 1]}"
                 f" ({r['rho']:+.2f})" for r in pre]
        text = (f"In their first {window} days, {plural} with {_join(parts)} tend to {OUTCOME_WORDS[target][1]} over "
                f"the next {horizon} days.")
        if flags and flags["line"]:
            text += " " + flags["line"]
        st = pre[0]["link"]
    elif strongest:
        text = (f"None of the numbers known before a sale has a clear link with later {TARGETS[target][3]} for these "
                f"{plural}; only {_lower_first(strongest['label'])} does ({strongest['rho']:+.2f}).")
        st = "weak"
    else:
        text = (f"None of the early numbers has a clear link with later {TARGETS[target][3]} for these {n} "
                f"{plural}.")
        st = "none"

    # every unit's position on each number, for the dot chart
    names = Q["ad_name"]
    dots = {"units": [{"id": str(Q.index[i]),
                       "name": str(names.iloc[i]) if isinstance(names.iloc[i], str) and names.iloc[i] else str(Q.index[i]),
                       "roas": _r(roas[i], 3), "spend": _r(Q["o_spend"].iloc[i], 0), "good": bool(good[i]),
                       "beat_be": bool(beat[i]) if beat is not None else None} for i in range(n)],
            "x": {r["feature"]: [_r(v, 6) for v in Q[r["feature"]].to_numpy(float)] for r in rows}}

    return {"enough": True, "units": n, "target": tinfo,
            "headline": {"text": text, "strength": st, "features": [r["feature"] for r in pre]},
            "correlations": rows, "flags": flags,
            "new": new_units(A, base, seg, rule, flags, window, level, min_early, campaign_ids) if rule else None,
            "dots": dots}


def new_units(A: pd.DataFrame, base: dict, seg: str, rule: list[dict], flags: dict | None, window: int,
              level: str, min_early: float, campaign_ids: list[str], max_rows: int = 40) -> dict:
    """Units that started spending in the last window + 7 days and still spent on the last day or the day before,
    checked against the red-flag rule on their first days so far."""
    last = base["last_day"]
    if last is None or A.empty:
        return {"rows": [], "since": None}
    since = last - pd.Timedelta(days=window + 6)
    m = in_segment(A, seg) & (A["d0"] >= since) & (A["last_spend_day"] >= last - pd.Timedelta(days=1)) \
        & (A["e_spend"] > 0)
    if campaign_ids:
        m &= A["campaign_id"].astype(str).isin(campaign_ids)
    X = A[m]
    if X.empty:
        return {"rows": [], "since": str(since.date())}
    fl, seen = count_flags(X, rule)
    odds = {b["flags"]: b for b in (flags or {}).get("buckets", [])}
    top = max(odds) if odds else 0
    cnames = base.get("unit_names", {}).get("campaign", pd.Series(dtype=object))
    rows = []
    for i in range(len(X)):
        r = X.iloc[i]
        days_in = int(min(window, (last - r["d0"]).days + 1))
        vals = []
        for f in rule:
            v = float(r[f["feature"]]) if math.isfinite(float(r[f["feature"]])) else None
            bad = v is not None and ((v <= f["cut"]) if f["side"] == "below" else (v > f["cut"]))
            vals.append({"feature": f["feature"], "value": _r(v, 6), "flag": bool(bad)})
        k = int(fl[i])
        b = odds.get(min(k, top))
        if r["e_spend"] < min_early:
            status = "too_early"
        else:
            status = "likely_below" if k >= 2 else "watch" if k == 1 else "on_track"
        nm = r["ad_name"]
        cid = str(r["campaign_id"]) if isinstance(r["campaign_id"], str) else None
        rows.append({"id": str(X.index[i]), "name": str(nm) if isinstance(nm, str) and nm else str(X.index[i]),
                     "campaign": str(cnames.get(cid)) if cid and cid in cnames.index else None,
                     "format": r["format"], "first_day": str(r["d0"].date()), "day": days_in, "of": window,
                     "spend": _r(r["e_spend"], 0), "values": vals, "flags": k, "checked": int(seen[i]),
                     "status": status, "past_good_share": b["good_share"] if b else None,
                     "past_units": b["ads"] if b else None})
    rank = {"likely_below": 0, "watch": 1, "on_track": 2, "too_early": 3}
    rows.sort(key=lambda x: (rank[x["status"]], -(x["spend"] or 0)))
    return {"rows": rows[:max_rows], "total": len(rows), "since": str(since.date()), "last_day": str(last.date())}


# ---------------------------------------------------------------------------------------------- entry point

def _key(segment: str, target: str, window: int, horizon: int, campaign_ids: list[str], level: str = "ad") -> str:
    raw = json.dumps([SCHEMA, level, segment, target, window, horizon, sorted(campaign_ids)])
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _cache_dir(root: Path) -> Path:
    return Path(root) / "outputs" / "oracle" / "early_signals"


def _how(window: int, horizon: int, target: str, be: float | None, min_early: float, min_out: float) -> str:
    tl, tnote = TARGETS[target][0], TARGETS[target][1]
    be_txt = f" Break-even ROAS is {be:g}." if be else " No break-even ROAS is set, so POAS, profit and break-even targets are off."
    return (
        f"Each ad's early window is its first {window} days from its first day with spend; its outcome window is the "
        f"next {horizon} days after that, so the early days are never part of the outcome. An ad counts if it spent at "
        f"least {_cur.sym()}{min_early:,.0f} in the early window and {_cur.sym()}{min_out:,.0f} in the outcome window, and its outcome window "
        f"has fully happened. Early numbers are worked out from the window's totals; a rate with nothing to divide by is "
        f"left out for that ad, not counted as zero. Costs and small rates are fitted on a log scale and clipped at the "
        f"1st and 99th percentile. Target: {tl}. {tnote}{be_txt} Each signal, and every set of two or three signals "
        f"that do not say the same thing (correlation above {CORR_SKIP}), is fitted by least squares and scored by "
        f"5-fold cross-validated R-squared on the same folds: the share of the difference between ads it explains on "
        f"ads it was not fitted on. A bigger set wins only if it explains at least {round(GAIN * 100)} points more. "
        f"Strength: 30% or more is strong, 15% moderate, 5% weak, under 5% none. Spend weights are capped at the "
        f"95th percentile. Segments need at least {MIN_ADS} ads. The share of sale days is a control, never a signal "
        f"to watch. This is association across past ads, not proof that changing a number changes the result."
    )


def _how_basic(window: int, horizon: int, target: str, be: float | None, min_early: float, min_out: float,
               level: str) -> str:
    one, many = LEVELS[level][1], LEVELS[level][2]
    tl = TARGETS[target][0]
    good = ("beat break-even ROAS" if target == "beat_be" else
            f"ended above the typical {one}: the middle {one}'s {tl} in the same group")
    return (
        f"Each {one}'s first days are its first {window} days from its first day with spend; the result is judged over "
        f"the next {horizon} days, so the first days are never part of it. A {one} counts if it spent at least "
        f"{_cur.sym()}{min_early:,.0f} in its first days and {_cur.sym()}{min_out:,.0f} after, and those days have fully happened. "
        f"The link is a rank correlation from -1 to +1: do {many} that rank higher on the early number also rank higher "
        f"on later {tl}? Strong is 0.4 or more, moderate 0.25, weak 0.1, and it only counts if it is unlikely to be "
        f"chance (under 1 in 20). The quarters split {many} into four equal groups by the early number; each shows the "
        f"share that {good}. Red flags: up to {MAX_FLAGS} of the clearest numbers known before any sale, skipping any that "
        f"repeat a stronger one (rank correlation above {FLAG_OVERLAP}); a {one} gets a flag when it lands in the worst "
        f"quarter on that number. On video {many}, watched 75% of video is always one of them: the bottom quarter gets a "
        f"flag even when the link is weak. Watched 25%, 50% and 75% are the share of plays that reached that much of "
        f"the video's length (3-second plays when Meta gave no plays count). The rule is re-built on the oldest {round(TRAIN_SHARE * 100)}% of {many} and checked "
        f"on the newest {round((1 - TRAIN_SHARE) * 100)}%, which it never saw. "
        f"{'An ad set or campaign takes the format of its ad with the most spend. ' if level != 'ad' else ''}"
        f"These are links across past {many}, not proof that changing a number changes the result: a retargeting "
        f"{one} can have both a high click-through rate and a high ROAS because of who it reaches."
    )


def early_signals(root: Path, segment: str = "all", target: str = "roas", window: int = 3, horizon: int = 28,
                  campaign_ids: list[str] | None = None, fresh: bool = False, breakeven: float | None = -1.0,
                  min_early_spend: float | None = None, min_outcome_spend: float | None = None,
                  level: str = "ad") -> dict:
    """The /api/desk/oracle/early-signals payload. breakeven=-1 reads the brand's break-even ROAS."""
    root = Path(root)
    campaign_ids = sorted({str(c).strip() for c in (campaign_ids or []) if str(c).strip()})
    if segment not in SEG:
        raise ValueError("segment must be one of " + ", ".join(SEG))
    if target not in TARGETS:
        raise ValueError("target must be one of " + ", ".join(TARGETS))
    if window not in WINDOWS:
        raise ValueError("window must be 3, 5 or 7")
    if horizon not in HORIZONS:
        raise ValueError("horizon must be 14 or 28")
    if level not in LEVELS:
        raise ValueError("level must be one of " + ", ".join(LEVELS))
    custom = breakeven != -1.0 or min_early_spend is not None or min_outcome_spend is not None

    cdir = _cache_dir(root)
    ver = _version(root)
    path = cdir / f"{_key(segment, target, window, horizon, campaign_ids, level)}.json"
    if not fresh and not custom and path.is_file():
        try:
            hit = json.loads(path.read_text(encoding="utf-8"))
            # its sentences carry money ("the quarter above $14.9"): a file written in another currency is rebuilt.
            # Files from before the cache noted it were written in rupees.
            if hit.get("version") == ver and _cur.code(hit.get("currency")) == _cur.active():
                out = hit["result"]
                out["cached"] = True
                return out
        except (OSError, ValueError, KeyError):
            pass

    t0 = time.perf_counter()
    if breakeven == -1.0:
        from core.engine.ad_analytics import breakeven as _be
        be = _be(root)
    else:
        be = breakeven
    be = float(be) if be else None
    if TARGETS[target][4] and not be:
        raise ValueError(f"{TARGETS[target][0]} needs a break-even ROAS, and this brand has none yet")

    base = load_base(root)
    d_early, d_out = thresholds(base, be, level)
    min_early = float(min_early_spend if min_early_spend is not None else d_early)
    min_out = float(min_outcome_spend if min_outcome_spend is not None else d_out)
    A = build_ads(base, window, horizon, level)
    if A.empty:
        raise FileNotFoundError(f"No {LEVELS[level][1]} has spent yet in this warehouse.")
    Q, excl = qualify(A, base, window, horizon, min_early, min_out, campaign_ids)

    per_seg: dict[str, dict] = {}
    per_basic: dict[str, dict] = {}
    for sid, *_ in SEGMENTS:
        Qs = Q[in_segment(Q, sid)]
        per_seg[sid] = analyse(Qs, sid, target, be, window, horizon, full=True, level=level)
        per_basic[sid] = basic(Qs, A, base, sid, target, be, window, horizon, level, min_early, campaign_ids)
    lv_word = LEVELS[level][2]
    seg_label = {s[0]: (s[1] if level == "ad" else f"{SEG_ADJ[s[0]].capitalize() or 'All'} {lv_word}"
                        + (" (by top ad)" if s[0] != "all" else "")) for s in SEGMENTS}
    # one row per segment with enough units: its rank correlation on every number, for the compare grid
    feats_seen: list[str] = []
    cmp_rows = []
    for s in SEGMENTS:
        b = per_basic[s[0]]
        if not b["enough"]:
            continue
        rho = {r["feature"]: r["rho"] for r in b["correlations"]}
        link = {r["feature"]: r["link"] for r in b["correlations"]}
        for f in rho:
            if f not in feats_seen:
                feats_seen.append(f)
        cmp_rows.append({"segment": s[0], "label": seg_label[s[0]], "units": b["units"], "rho": rho, "link": link})
    order = [f[0] for f in FEATURES if f[0] in feats_seen]
    corr_compare = {"features": order, "labels": {f: FEAT[f][1] for f in order}, "rows": cmp_rows}

    targets_opt = [{"id": t, "label": v[0], "note": v[1]} for t, v in TARGETS.items() if be or not v[4]]
    seg_opt = [{"id": s[0], "label": seg_label[s[0]], "ads": per_seg[s[0]]["ads"], "enough": per_seg[s[0]]["enough"]}
               for s in SEGMENTS]
    lvl_opt = [{"id": k, "label": v[0]} for k, v in LEVELS.items()]
    compare = []
    for s in SEGMENTS:
        r = per_seg[s[0]]
        if not r["enough"]:
            continue
        bs, bb = r.get("best_single"), r.get("best")
        compare.append({"segment": s[0], "label": seg_label[s[0]], "ads": r["ads"],
                        "best_single": bs["feature"] if bs else None,
                        "best_single_cv_r2": bs["cv_r2"] if bs else None,
                        "best_set": bb["features"] if bb else [],
                        "best_set_cv_r2": bb["cv_r2"] if bb else None})
    secs = round(time.perf_counter() - t0, 2)
    now = datetime.now().isoformat(timespec="seconds")
    how = _how(window, horizon, target, be, min_early, min_out)
    how_basic = _how_basic(window, horizon, target, be, min_early, min_out, level)
    first, last = base["first_day"], base["last_day"]
    ads_seen = int(len(A))
    since = base.get("depth_since")
    # how far plays got (25/50/75%): never pulled, or pulled from a day on. The screen says "not pulled yet" for a
    # feature that is missing because of this, instead of showing 0.
    depth = {"pulled": since is not None, "since": str(since.date()) if since is not None else None,
             "features": [{"id": f, "label": FEAT[f][1]} for f in DEPTH_FEATURES],
             "units_with_data": int(np.isfinite(A[LOW_COMPLETION].to_numpy(float)).sum())}

    results = {}
    for s in SEGMENTS:
        sid = s[0]
        r = per_seg[sid]
        excluded = dict(excl)
        excluded["other_segment"] = int(len(Q) - r["ads"])
        results[sid] = {
            "ok": True,
            "params": {"segment": sid, "target": target, "window": window, "horizon": horizon,
                       "campaign_ids": campaign_ids, "level": level},
            "options": {"segments": seg_opt, "targets": targets_opt, "windows": list(WINDOWS),
                        "horizons": list(HORIZONS), "levels": lvl_opt},
            "data": {"first_day": str(first.date()) if first is not None else None,
                     "last_day": str(last.date()) if last is not None else None,
                     "ads_seen": ads_seen, "ads_used": r["ads"], "breakeven_roas": be,
                     "min_early_spend": round(min_early), "min_outcome_spend": round(min_out),
                     "excluded": excluded, "video_depth": {**depth, "applies": sid == "video"}},
            "headline": r["headline"],
            "watch": r["watch"],
            "singles": r["singles"],
            "combos": r["combos"],
            "scatter": r["scatter"],
            "compare": compare,
            "basic": {**per_basic[sid], "compare": corr_compare, "how": how_basic},
            "how": how,
            "computed_at": now,
            "seconds": secs,
            "cached": False,
        }
    if not custom and _version(root) == ver:   # nothing changed while it ran: keep every segment for the next click
        try:
            cdir.mkdir(parents=True, exist_ok=True)
            for sid, res in results.items():
                p = cdir / f"{_key(sid, target, window, horizon, campaign_ids, level)}.json"
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps({"version": ver, "currency": _cur.active(), "result": res}, ensure_ascii=False, default=str),
                               encoding="utf-8")
                tmp.replace(p)
        except OSError:
            pass
    return results[segment]


def summary(res: dict) -> str:
    """A short readable summary for the command line."""
    d = res["data"]
    lines = [f"{res['params']['segment']} / {res['params']['target']} / first {res['params']['window']} days, "
             f"judged over {res['params']['horizon']}: {d['ads_used']} of {d['ads_seen']} ads used "
             f"(break-even ROAS {d['breakeven_roas']}, min early {_cur.sym()}{d['min_early_spend']:,}, "
             f"min outcome {_cur.sym()}{d['min_outcome_spend']:,}; {res['seconds']}s{' cached' if res.get('cached') else ''})",
             f"Headline [{res['headline']['strength']}]: {res['headline']['text']}"]
    if res["singles"]:
        lines.append("Signals on their own (CV R2, better, spearman, p, n):")
        for s in res["singles"]:
            lines.append(f"  {s['label'][:40]:40} {s['cv_r2']:+.3f}  {s['better']:6} {s['spearman']:+.2f}  "
                         f"p={s['p']:.4f}  n={s['n']}{'  (control)' if s['control'] else ''}")
    for size in ("1", "2", "3"):
        for c in res["combos"][size][:1]:
            lines.append(f"Best {size}: {', '.join(c['features'])}  CV R2 {c['cv_r2']:.3f}  R2 {c['r2']:.3f}  "
                         f"max VIF {c['max_vif']}")
    for w in res["watch"]:
        lines.append("Watch: " + w["line"])
    b = res.get("basic") or {}
    if b:
        lines.append(f"BASIC [{(b.get('headline') or {}).get('strength')}]: {(b.get('headline') or {}).get('text')}")
        for r in b.get("correlations", []):
            lines.append(f"  {r['label'][:40]:40} {r['rho']:+.2f}  {r['link']:8} n={r['n']}  {r['stage_label']}")
        f = b.get("flags")
        if f:
            lines.append("  Red flags: " + "; ".join(x["text"] for x in f["rule"]))
            for k in f["buckets"]:
                lines.append(f"    {k['flags']}{'+' if k['plus'] else ''} flags: {k['ads']} units, good {k['good_share']}")
            if f.get("check"):
                lines.append("  " + str(f["check"]["line"]))
        nw = b.get("new")
        if nw:
            lines.append(f"  New since {nw['since']}: {nw.get('total', 0)} units; "
                         + ", ".join(f"{r['name'][:30]} ({r['flags']} flags, {r['status']})" for r in nw["rows"][:5]))
    if res["compare"]:
        lines.append("Compare segments:")
        for c in res["compare"]:
            lines.append(f"  {c['label']:22} ads {c['ads']:4}  best single {c['best_single']} "
                         f"({c['best_single_cv_r2']})  best set {', '.join(c['best_set'])} ({c['best_set_cv_r2']})")
    return "\n".join(lines)


def payload_keys() -> tuple[str, ...]:
    return ("ok", "params", "options", "data", "headline", "watch", "singles", "combos", "scatter", "compare", "basic",
            "how", "computed_at", "seconds")


__all__: list[Any] = ["early_signals", "summary", "t_pvalue", "betainc", "wls", "cv_r2", "max_vif", "spearman",
                      "build_ads", "load_base", "analyse", "SEGMENTS", "TARGETS", "FEATURES"]
