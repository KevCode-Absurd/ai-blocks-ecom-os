"""Early signals: which first-days numbers of a new ad go with its later ROAS, POAS, profit or revenue
(docs/prds/22-PRD-EARLY-SIGNALS.md).

For every ad that has spent:
  early window   = its first N calendar days from the first day with spend (N = 3, 5 or 7)
  outcome window = the next H days after the early window (H = 14 or 28); never overlaps the early window

Features are built from early-window SUMS (never averages of daily ratios). A ratio with a zero denominator is
missing for that ad, not 0. The stats are pure numpy: weighted least squares, slope p-values from the
t-distribution (regularized incomplete beta), 5-fold cross-validated R-squared with one fixed set of folds,
VIF, Spearman, an exhaustive search over all 1-, 2- and 3-feature sets, and quartile thresholds.

Read only: the brand warehouse (and the landing files for video plays and watch time). Writes only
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
    ("hook_rate", "Video starts per view", "pct", "log", "video", False),
    ("hold_rate", "Watched to the end (ThruPlay) per view", "pct", "log", "video", False),
    ("avg_watch_s", "Average watch time (seconds)", "s", "log", "video", False),
    ("sale_share", "Share of early days that were sale days", "pct", "lin", "all", True),
)
FEAT = {f[0]: f for f in FEATURES}

_SUMS = ("spend", "impressions", "reach", "link_clicks", "lpv", "atc", "ic", "purchases", "value", "thruplays",
         "video_plays")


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
        days = con.execute(
            f"""SELECT ad_id, campaign_id, CAST(date AS DATE) AS date, {col('spend')}, {col('impressions')},
                       {col('reach')}, {col('link_clicks')}, {col('landing_page_views', 'lpv')},
                       {col('add_to_cart', 'atc')}, {col('initiate_checkout', 'ic')}, {col('purchases')},
                       {col('purchase_value', 'value')}, {col('thruplays')}, {promo} AS promo
                FROM main.meta_daily_insights WHERE level = 'ad' AND ad_id IS NOT NULL""").df()
        cre = pd.DataFrame(columns=["ad_id", "format", "ad_name", "product_set_id"])
        ccols = set(_cols(con, "meta_creatives"))
        if {"ad_id", "format"} <= ccols:
            sel = ["ad_id", "format"] + [c for c in ("ad_name", "product_set_id") if c in ccols]
            cre = con.execute(f"SELECT {', '.join(sel)} FROM main.meta_creatives").df()
    finally:
        con.close()

    days["ad_id"] = days["ad_id"].astype(str)
    days["date"] = pd.to_datetime(days["date"])
    days["video_plays"] = np.nan
    days["watch_s"] = np.nan

    # video plays and average watch time live only in the landing file
    csv = root / "meta" / "insights_ad_daily.csv"
    names = pd.Series(dtype=object)
    cc = _csv_cols(csv)
    if {"date_start", "ad_id"} <= set(cc):
        use = [c for c in ("date_start", "ad_id", "video_plays", "video_avg_watch_time_s", "ad_name") if c in cc]
        v = pd.read_csv(csv, usecols=use, dtype={"ad_id": str, "ad_name": str})
        v["date"] = pd.to_datetime(v["date_start"], errors="coerce")
        if "ad_name" in v:
            names = v.dropna(subset=["ad_name"]).groupby("ad_id")["ad_name"].last()
        vc = [c for c in ("video_plays", "video_avg_watch_time_s") if c in v]
        if vc:
            g = v.dropna(subset=["date"]).groupby(["ad_id", "date"], as_index=False)[vc].max()
            days = days.drop(columns=["video_plays", "watch_s"]).merge(g, on=["ad_id", "date"], how="left")
            days = days.rename(columns={"video_avg_watch_time_s": "watch_s"})
            for c in ("video_plays", "watch_s"):
                if c not in days:
                    days[c] = np.nan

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
    return {
        "days": days,
        "creatives": cre,
        "promo_days": promo_days.astype("int64"),
        "first_day": spent["date"].min() if len(spent) else None,
        "last_day": spent["date"].max() if len(spent) else None,
        "aov": float(tot["value"] / tot["purchases"]) if tot["purchases"] > 0 else None,
        "account_roas": float(tot["value"] / tot["spend"]) if tot["spend"] > 0 else None,
        "median_daily_spend": float(spent.groupby("ad_id")["spend"].mean().median()) if len(spent) else 0.0,
    }


# ---------------------------------------------------------------------------------------------- dataset

def thresholds(base: dict, be: float | None) -> tuple[float, float]:
    """Default min early spend and min outcome spend (PRD 22, "Which ads count")."""
    min_early = max(300.0, 0.2 * (base.get("median_daily_spend") or 0.0))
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


def build_ads(base: dict, window: int, horizon: int) -> pd.DataFrame:
    """One row per ad with spend: first spend day, early and outcome window sums, early features, segment facts."""
    days = base["days"]
    spent = days[days["spend"] > 0]
    if spent.empty:
        return pd.DataFrame()
    d0 = spent.groupby("ad_id")["date"].min().rename("d0")
    camp = days.dropna(subset=["campaign_id"]).groupby("ad_id")["campaign_id"].first()
    x = days.merge(d0, left_on="ad_id", right_index=True, how="inner")
    k = (x["date"] - x["d0"]).dt.days.to_numpy()
    early = x[(k >= 0) & (k < window)]
    out = x[(k >= window) & (k < window + horizon)]

    E = early.groupby("ad_id")[list(_SUMS)].sum(min_count=1)
    ws = early[(early["spend"] > 0) & early["watch_s"].notna()]
    watch = (ws["watch_s"] * ws["spend"]).groupby(ws["ad_id"]).sum() / ws.groupby("ad_id")["spend"].sum()
    O = out.groupby("ad_id")[["spend", "purchases", "value"]].sum()

    A = pd.DataFrame(index=d0.index)
    A["d0"] = d0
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
    A["hook_rate"] = _ratio(A["e_video_plays"].to_numpy(float), imp)      # NaN plays stay missing
    A["hold_rate"] = _ratio(A["e_thruplays"].to_numpy(float), imp)
    A["avg_watch_s"] = A["watch_s"]

    pdays = base["promo_days"]
    s = A["d0"].to_numpy(dtype="datetime64[D]").astype("int64")
    A["sale_share"] = (np.searchsorted(pdays, s + window) - np.searchsorted(pdays, s)) / float(window)

    cre = base["creatives"]
    A["format"] = cre["format"].reindex(A.index).fillna("unknown").astype(str).str.lower()
    ps = cre["product_set_id"].reindex(A.index)
    A["has_product_set"] = ps.notna() & ~ps.astype(str).str.strip().isin(("", "nan", "None", "0"))
    A["ad_name"] = cre["ad_name"].reindex(A.index)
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
        return f"₹{v:,.0f}" if abs(v) >= 100 else f"₹{v:,.1f}" if abs(v) >= 10 else f"₹{v:,.2f}"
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
            full: bool = True) -> dict:
    """Fit one segment. full=False returns only what the compare table needs."""
    n_ads = len(Q)
    _, _, noun, plural = SEG[seg]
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
    headline = _headline(best, seg, target, window, horizon, n_ads)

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


def _headline(best: dict | None, seg: str, target: str, window: int, horizon: int, n_ads: int) -> dict:
    _, _, noun, plural = SEG[seg]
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


# ---------------------------------------------------------------------------------------------- entry point

def _key(segment: str, target: str, window: int, horizon: int, campaign_ids: list[str]) -> str:
    raw = json.dumps([segment, target, window, horizon, sorted(campaign_ids)])
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _cache_dir(root: Path) -> Path:
    return Path(root) / "outputs" / "oracle" / "early_signals"


def _how(window: int, horizon: int, target: str, be: float | None, min_early: float, min_out: float) -> str:
    tl, tnote = TARGETS[target][0], TARGETS[target][1]
    be_txt = f" Break-even ROAS is {be:g}." if be else " No break-even ROAS is set, so POAS, profit and break-even targets are off."
    return (
        f"Each ad's early window is its first {window} days from its first day with spend; its outcome window is the "
        f"next {horizon} days after that, so the early days are never part of the outcome. An ad counts if it spent at "
        f"least ₹{min_early:,.0f} in the early window and ₹{min_out:,.0f} in the outcome window, and its outcome window "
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


def early_signals(root: Path, segment: str = "all", target: str = "roas", window: int = 3, horizon: int = 28,
                  campaign_ids: list[str] | None = None, fresh: bool = False, breakeven: float | None = -1.0,
                  min_early_spend: float | None = None, min_outcome_spend: float | None = None) -> dict:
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
    custom = breakeven != -1.0 or min_early_spend is not None or min_outcome_spend is not None

    cdir = _cache_dir(root)
    ver = _version(root)
    path = cdir / f"{_key(segment, target, window, horizon, campaign_ids)}.json"
    if not fresh and not custom and path.is_file():
        try:
            hit = json.loads(path.read_text(encoding="utf-8"))
            if hit.get("version") == ver:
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
    d_early, d_out = thresholds(base, be)
    min_early = float(min_early_spend if min_early_spend is not None else d_early)
    min_out = float(min_outcome_spend if min_outcome_spend is not None else d_out)
    A = build_ads(base, window, horizon)
    if A.empty:
        raise FileNotFoundError("No ad has spent yet in this warehouse.")
    Q, excl = qualify(A, base, window, horizon, min_early, min_out, campaign_ids)

    per_seg: dict[str, dict] = {}
    for sid, *_ in SEGMENTS:
        Qs = Q[in_segment(Q, sid)]
        per_seg[sid] = analyse(Qs, sid, target, be, window, horizon, full=True)

    targets_opt = [{"id": t, "label": v[0], "note": v[1]} for t, v in TARGETS.items() if be or not v[4]]
    seg_opt = [{"id": s[0], "label": s[1], "ads": per_seg[s[0]]["ads"], "enough": per_seg[s[0]]["enough"]}
               for s in SEGMENTS]
    compare = []
    for s in SEGMENTS:
        r = per_seg[s[0]]
        if not r["enough"]:
            continue
        bs, bb = r.get("best_single"), r.get("best")
        compare.append({"segment": s[0], "label": s[1], "ads": r["ads"],
                        "best_single": bs["feature"] if bs else None,
                        "best_single_cv_r2": bs["cv_r2"] if bs else None,
                        "best_set": bb["features"] if bb else [],
                        "best_set_cv_r2": bb["cv_r2"] if bb else None})
    secs = round(time.perf_counter() - t0, 2)
    now = datetime.now().isoformat(timespec="seconds")
    how = _how(window, horizon, target, be, min_early, min_out)
    first, last = base["first_day"], base["last_day"]
    ads_seen = int(len(A))

    results = {}
    for s in SEGMENTS:
        sid = s[0]
        r = per_seg[sid]
        excluded = dict(excl)
        excluded["other_segment"] = int(len(Q) - r["ads"])
        results[sid] = {
            "ok": True,
            "params": {"segment": sid, "target": target, "window": window, "horizon": horizon,
                       "campaign_ids": campaign_ids},
            "options": {"segments": seg_opt, "targets": targets_opt, "windows": list(WINDOWS),
                        "horizons": list(HORIZONS)},
            "data": {"first_day": str(first.date()) if first is not None else None,
                     "last_day": str(last.date()) if last is not None else None,
                     "ads_seen": ads_seen, "ads_used": r["ads"], "breakeven_roas": be,
                     "min_early_spend": round(min_early), "min_outcome_spend": round(min_out),
                     "excluded": excluded},
            "headline": r["headline"],
            "watch": r["watch"],
            "singles": r["singles"],
            "combos": r["combos"],
            "scatter": r["scatter"],
            "compare": compare,
            "how": how,
            "computed_at": now,
            "seconds": secs,
            "cached": False,
        }
    if not custom and _version(root) == ver:   # nothing changed while it ran: keep every segment for the next click
        try:
            cdir.mkdir(parents=True, exist_ok=True)
            for sid, res in results.items():
                p = cdir / f"{_key(sid, target, window, horizon, campaign_ids)}.json"
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps({"version": ver, "result": res}, ensure_ascii=False, default=str),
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
             f"(break-even ROAS {d['breakeven_roas']}, min early ₹{d['min_early_spend']:,}, "
             f"min outcome ₹{d['min_outcome_spend']:,}; {res['seconds']}s{' cached' if res.get('cached') else ''})",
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
    if res["compare"]:
        lines.append("Compare segments:")
        for c in res["compare"]:
            lines.append(f"  {c['label']:22} ads {c['ads']:4}  best single {c['best_single']} "
                         f"({c['best_single_cv_r2']})  best set {', '.join(c['best_set'])} ({c['best_set_cv_r2']})")
    return "\n".join(lines)


def payload_keys() -> tuple[str, ...]:
    return ("ok", "params", "options", "data", "headline", "watch", "singles", "combos", "scatter", "compare", "how",
            "computed_at", "seconds")


__all__: list[Any] = ["early_signals", "summary", "t_pvalue", "betainc", "wls", "cv_r2", "max_vif", "spearman",
                      "build_ads", "load_base", "analyse", "SEGMENTS", "TARGETS", "FEATURES"]
