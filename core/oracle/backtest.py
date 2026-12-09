"""Rolling-origin backtest, hill-climb tuning and range calibration (PRD 19, section 7).

Stand on a past Monday, forecast the next 7 / 14 / 30 days with only what was known then, compare with what really
happened. Origins are split in time: oldest 60% train (tune), next 20% validation (pick + fit ranges), newest 20%
holdout (the number we quote, read once).

Efficiency mode (the headline): the forecast is given the spend that really happened in the window, so the error is
purely "how good was our ROAS", including the budget curve on real budget changes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from core.oracle import model as M
from core.oracle.model import Params
from core.oracle.panel import LEVELS, Panel

HORIZONS = (7, 14, 30)
SETTLE_DAYS = 3          # never score a window that ends inside the last 3 days (conversions still settling)
MIN_HISTORY = 120
QUANTS = (0.1, 0.5, 0.9)

GRID: dict[str, tuple[float, ...]] = {
    "half_life": (3.0, 7.0, 14.0, 28.0, 56.0, 112.0),
    "k_days": (0.0, 7.0, 28.0, 56.0, 112.0, 224.0, 448.0, 896.0),
    "events": (0.0, 0.25, 0.5, 0.75, 1.0, 1.5),
    "delta": (0.0, 0.1, 0.2, 0.35, 0.5),
    "tau": (7.0, 14.0, 28.0),
    "b": (1.0, 0.9, 0.8, 0.7, 0.6, 0.5),
    "pool_half_life": (28.0, 56.0, 112.0, 224.0, 448.0),
}
LEVEL_KNOBS = {"campaign": ("half_life", "k_days", "events", "b"),
               "adset": ("half_life", "k_days", "events", "b"),
               "ad": ("half_life", "k_days", "events", "delta", "tau", "b")}


def origins(p: Panel, horizon_max: int = 30) -> list[int]:
    """Every Monday with MIN_HISTORY days behind it and a full settled window ahead."""
    last = p.n_days - 1 - SETTLE_DAYS - horizon_max
    out = [t for t in range(MIN_HISTORY, last + 1) if p.days[t].weekday() == 0]
    return out


def split(orig: list[int]) -> dict[str, list[int]]:
    n = len(orig)
    a, b = int(n * 0.6), int(n * 0.8)
    return {"train": orig[:a], "validation": orig[a:b], "holdout": orig[b:]}


def run(p: Panel, orig: list[int], params: Params, levels: tuple[str, ...] = LEVELS,
        horizons: tuple[int, ...] = HORIZONS) -> pd.DataFrame:
    """One row per (origin, level, horizon, live entity that spent in the window)."""
    rows: list[pd.DataFrame] = []
    for t in orig:
        sts = M.states(p, t, params)
        for level in levels:
            g = p.grids[level]
            st = sts[level]
            for h in horizons:
                if t + h >= p.n_days:
                    continue
                act_s = g.spend[:, t + 1 : t + 1 + h].sum(axis=1)
                act_r = g.revenue[:, t + 1 : t + 1 + h].sum(axis=1)
                act_k = g.purchases[:, t + 1 : t + 1 + h].sum(axis=1)
                m = st.live & (act_s > 0)
                if not m.any():
                    continue
                roas, _ = M.forecast(p, t, h, params, level, daily_spend=act_s / h, sts=sts)
                n7, n28 = M.naive(st, 7), M.naive(st, 28)
                ev = float(p.event_day[t + 1 : t + 1 + h].mean())
                be = p.breakeven(t)
                idx = np.flatnonzero(m)
                cst = sts["campaign"]
                cg = p.grids["campaign"]
                camp7 = np.array([cst.spend7[cg.index[c]] if c in cg.index else 0.0 for c in g.campaign])
                rows.append(pd.DataFrame({
                    "origin": t, "level": level, "h": h, "i": idx,
                    "pool": [g.pool[i] for i in idx],
                    "spend": act_s[idx], "rev": act_r[idx], "orders": act_k[idx],
                    "pred": roas[idx] * act_s[idx], "naive7": n7[idx] * act_s[idx], "naive28": n28[idx] * act_s[idx],
                    "size28": st.spend28[idx], "age": st.age[idx], "event_share": ev, "be": be,
                    "roas_now": n7[idx], "pred_roas": roas[idx], "roas28": n28[idx],
                    "share7": np.where(camp7[idx] > 0, st.spend7[idx] / np.maximum(camp7[idx], 1e-9), 0.0),
                }))
    if not rows:
        return pd.DataFrame(columns=["origin", "level", "h", "i", "pool", "spend", "rev", "pred", "naive7", "naive28"])
    return pd.concat(rows, ignore_index=True)


def wape(pred: np.ndarray | pd.Series, act: np.ndarray | pd.Series) -> float:
    a = float(np.sum(np.asarray(act, dtype=float)))
    return float(np.sum(np.abs(np.asarray(pred, dtype=float) - np.asarray(act, dtype=float)))) / a if a > 0 else float("nan")


def bias(pred: np.ndarray | pd.Series, act: np.ndarray | pd.Series) -> float:
    a = float(np.sum(np.asarray(act, dtype=float)))
    return float(np.sum(np.asarray(pred, dtype=float)) - a) / a if a > 0 else float("nan")


AOV_CV = 0.8   # spread of order values for one brand; refined per brand by `aov_cv`


_MAD_CACHE: dict[float, tuple[np.ndarray, np.ndarray]] = {}


def _mad_curve(cv: float) -> tuple[np.ndarray, np.ndarray]:
    """Relative mean absolute deviation of revenue when k orders are expected and each order's value has spread cv
    (Poisson count x log-normal values), by simulation once per brand."""
    key = round(cv, 2)
    if key in _MAD_CACHE:
        return _MAD_CACHE[key]
    rng = np.random.default_rng(7)
    ks = np.array([0.5, 1, 2, 3, 5, 8, 12, 20, 35, 60, 100, 200, 400, 1000], dtype=float)
    sig = math.sqrt(math.log(1 + cv * cv))
    out = []
    for k in ks:
        n = rng.poisson(k, 4000)
        tot = np.array([rng.lognormal(-sig * sig / 2, sig, int(c)).sum() for c in n])
        out.append(float(np.mean(np.abs(tot - k)) / k))
    _MAD_CACHE[key] = (ks, np.array(out))
    return _MAD_CACHE[key]


def noise_floor(df: pd.DataFrame, aov_cv: float = AOV_CV) -> float:
    """The WAPE a perfect oracle would still have: even knowing the true rate, orders arrive by chance and each
    order's value varies. No model can go below this line."""
    rev = df["rev"].to_numpy(dtype=float)
    a = float(rev.sum())
    if a <= 0:
        return float("nan")
    k = np.maximum(df["orders"].to_numpy(dtype=float), 0.5) if "orders" in df else np.ones(len(rev))
    ks, mad = _mad_curve(aov_cv)
    return float(np.sum(rev * np.interp(np.log(k), np.log(ks), mad))) / a


def loss(df: pd.DataFrame) -> float:
    """Tuning loss: mean revenue WAPE over the horizons (each horizon counts the same)."""
    vals = [wape(d["pred"], d["rev"]) for _, d in df.groupby("h")]
    vals = [v for v in vals if not math.isnan(v)]
    return float(np.mean(vals)) if vals else float("inf")


# ----------------------------------------------------------------- tuning (hill climb)

@dataclass
class TuneLog:
    steps: list[dict[str, Any]] = field(default_factory=list)


def tune(p: Panel, train: list[int], validation: list[int], start: Params | None = None,
         rounds: int = 2, log: TuneLog | None = None) -> Params:
    """Coordinate search per level (campaign first, then ad set, then ad, since each borrows from the one above).
    A knob value is taken when it lowers the train loss; the level's result is kept only if validation agrees."""
    params = start or Params()
    log = log or TuneLog()
    for level in LEVELS:
        base_val = loss(run(p, validation, params, levels=(level,)))
        best = params
        best_train = loss(run(p, train, best, levels=(level,)))
        for _ in range(rounds):
            moved = False
            for knob in LEVEL_KNOBS[level] + (("pool_half_life",) if level == "campaign" else ()):
                for v in GRID[knob]:
                    lp = best.level(level)
                    if knob == "pool_half_life":
                        if best.pool_half_life == v:
                            continue
                        cand = replace(best, pool_half_life=v)
                    elif getattr(lp, knob) == v:
                        continue
                    else:
                        cand = best.with_level(level, replace(lp, **{knob: v}))
                    l_tr = loss(run(p, train, cand, levels=(level,)))
                    if l_tr < best_train - 1e-4:
                        best, best_train, moved = cand, l_tr, True
                        log.steps.append({"level": level, "knob": knob, "value": v, "train_loss": round(l_tr, 4)})
            if not moved:
                break
        val = loss(run(p, validation, best, levels=(level,)))
        keep = val <= base_val + 1e-4
        log.steps.append({"level": level, "validation_before": round(base_val, 4), "validation_after": round(val, 4),
                          "kept": keep})
        if keep:
            params = best
    return params


# ----------------------------------------------------------------- calibration (honest ranges)

def size_bucket(size28: np.ndarray | pd.Series, edges: list[float]) -> np.ndarray:
    return np.searchsorted(np.asarray(edges, dtype=float), np.asarray(size28, dtype=float), side="right")


def _wq(x: np.ndarray, w: np.ndarray, q: float) -> float:
    o = np.argsort(x)
    cw = np.cumsum(w[o])
    if cw[-1] <= 0:
        return float(np.quantile(x, q))
    return float(x[o][min(int(np.searchsorted(cw, q * cw[-1])), len(x) - 1)])


def calibrate(df: pd.DataFrame) -> dict[str, Any]:
    """Quantiles of actual / predicted revenue by level, horizon and expected revenue size, from validation rows.
    The middle stays the model's own forecast (shifting it to fit one season made the next season worse); the
    edges (p10, p90) count every entity once, so 8 in 10 entities should land inside the range."""
    table: dict[str, Any] = {}
    for (level, h), d in df.groupby(["level", "h"]):
        d = d[d["pred"] > 0]
        if len(d) < 10:
            continue
        sz = d["pred"].to_numpy(dtype=float)       # bucket by expected revenue in the window (known live too)
        edges = [float(np.quantile(sz, 1 / 3)), float(np.quantile(sz, 2 / 3))]
        b = size_bucket(sz, edges)
        r = (d["rev"] / d["pred"]).to_numpy(dtype=float)
        buckets: list[list[float]] = []
        for k in range(3):
            m = b == k
            if m.sum() < 8:
                m = np.ones_like(b, dtype=bool)
            lo, hi = float(np.quantile(r[m], 0.1)), float(np.quantile(r[m], 0.9))
            buckets.append([min(lo, 1.0), 1.0, max(hi, 1.0)])
        table[f"{level}:{int(h)}"] = {"edges": edges, "q": buckets, "n": int(len(d))}
    return table


def apply_ranges(cal: dict[str, Any], level: str, h: int, pred: np.ndarray, size: np.ndarray) -> np.ndarray:
    """(n, 3) array of p10, p50, p90 of `pred` (revenue or ROAS: the ratios are scale-free).
    `size` is the expected revenue in the window, which picks the bucket."""
    key = f"{level}:{h}"
    if key not in cal:
        near = [k for k in cal if k.startswith(level + ":")]
        if not near:
            return np.stack([pred * 0.6, pred, pred * 1.5], axis=1)
        key = min(near, key=lambda k: abs(int(k.split(":")[1]) - h))
    c = cal[key]
    b = size_bucket(size, c["edges"])
    q = np.asarray(c["q"], dtype=float)[np.clip(b, 0, 2)]
    return pred[:, None] * q


def score(df: pd.DataFrame, cal: dict[str, Any] | None, aov_cv: float = AOV_CV) -> dict[str, Any]:
    """Headline numbers by level and horizon: WAPE of the calibrated median, skill vs naive, bias, coverage."""
    out: dict[str, Any] = {}
    for (level, h), d in df.groupby(["level", "h"]):
        pred = d["pred"].to_numpy(dtype=float)
        rng = apply_ranges(cal, str(level), int(h), pred, pred) if cal else None
        p50 = rng[:, 1] if rng is not None else pred
        act = d["rev"].to_numpy(dtype=float)
        w_or = wape(p50, act)
        w_n7 = wape(d["naive7"], act)
        w_n28 = wape(d["naive28"], act)
        cov = float(np.mean((act >= rng[:, 0]) & (act <= rng[:, 2]))) if rng is not None else None
        cov_sp = (float(np.sum(d["spend"].to_numpy() * ((act >= rng[:, 0]) & (act <= rng[:, 2]))) / d["spend"].sum())
                  if rng is not None else None)
        out[f"{level}:{int(h)}"] = {
            "level": level, "h": int(h), "n": int(len(d)), "origins": int(d["origin"].nunique()),
            "wape": round(w_or, 4), "wape_raw": round(wape(pred, act), 4),
            "wape_naive7": round(w_n7, 4), "wape_naive28": round(w_n28, 4),
            "skill_vs_naive7": round(1 - w_or / w_n7, 4) if w_n7 > 0 else None,
            "skill_vs_best_naive": round(1 - w_or / min(w_n7, w_n28), 4) if min(w_n7, w_n28) > 0 else None,
            "bias": round(bias(p50, act), 4), "bias_raw": round(bias(pred, act), 4),
            "noise_floor": round(noise_floor(d, aov_cv), 4),
            "gap_closed": gap_closed(w_or, min(w_n7, w_n28), noise_floor(d, aov_cv)),
            "coverage80": round(cov, 4) if cov is not None else None,
            "coverage80_spend": round(cov_sp, 4) if cov_sp is not None else None,
            "spend": float(d["spend"].sum()), "revenue": float(act.sum()),
        }
    return out


def rank_skill(df: pd.DataFrame, panel: Panel, h: int = 14, level: str = "ad") -> dict[str, Any]:
    """Keep or cut is a ranking job: Meta moves spend between the ads of a campaign, so what matters is which ads
    will do worse than their siblings. Score: share of same-campaign ad pairs that the forecast puts in the right
    order of real ROAS (0.5 = coin flip), weighted by the smaller spend of the pair. Oracle vs last 7 days."""
    d = df[(df["level"] == level) & (df["h"] == h) & (df["spend"] > 0)].copy()
    if d.empty:
        return {}
    g = panel.grids[level]
    d["camp"] = [g.campaign[i] for i in d["i"]]
    d["act"] = d["rev"] / d["spend"]
    tot = {"oracle": 0.0, "naive7": 0.0, "naive28": 0.0, "meta_share": 0.0}
    wsum = 0.0
    pairs = 0
    for _, grp in d.groupby(["origin", "camp"]):
        if len(grp) < 2:
            continue
        a = grp["act"].to_numpy(dtype=float)
        sp = grp["spend"].to_numpy(dtype=float)
        po = grp["pred_roas"].to_numpy(dtype=float)
        pn = grp["roas_now"].to_numpy(dtype=float)
        p28 = grp["roas28"].to_numpy(dtype=float)
        psh = grp["share7"].to_numpy(dtype=float)
        ii, jj = np.triu_indices(len(grp), 1)
        diff = a[ii] - a[jj]
        keep = np.abs(diff) > 1e-9
        ii, jj, diff = ii[keep], jj[keep], diff[keep]
        if not len(ii):
            continue
        w = np.minimum(sp[ii], sp[jj])
        for name, pr in (("oracle", po), ("naive7", pn), ("naive28", p28), ("meta_share", psh)):
            pd_ = pr[ii] - pr[jj]
            ok = np.where(pd_ == 0, 0.5, (np.sign(pd_) == np.sign(diff)).astype(float))
            tot[name] += float(np.sum(w * ok))
        wsum += float(np.sum(w))
        pairs += len(ii)
    if wsum <= 0:
        return {}
    return {"pairs": pairs, **{k: round(v / wsum, 4) for k, v in tot.items()}}


def gap_closed(wape_model: float, wape_naive: float, floor: float) -> float | None:
    """How much of the road from 'best naive guess' to 'perfect oracle' we have covered (0 = naive, 1 = oracle)."""
    span = wape_naive - floor
    return round((wape_naive - wape_model) / span, 4) if span > 1e-6 else None


def ablation(p: Panel, orig: list[int], params: Params, cal: dict[str, Any] | None) -> list[dict[str, Any]]:
    """What each layer adds, on the holdout: switch one layer off at a time and see how the error moves."""
    def off(fn: Any) -> Params:
        return Params(campaign=fn(params.campaign), adset=fn(params.adset), ad=fn(params.ad),
                      pool_half_life=params.pool_half_life)
    variants: list[tuple[str, str, Params]] = [
        ("full", "Everything on", params),
        ("no_shrink", "No borrowing from parent", off(lambda lp: replace(lp, k_days=0.0))),
        ("no_events", "No sale and festival layer", off(lambda lp: replace(lp, events=0.0))),
        ("no_fatigue", "No ad fatigue", off(lambda lp: replace(lp, delta=0.0))),
        ("no_budget", "No budget curve", off(lambda lp: replace(lp, b=1.0))),
        ("slow_memory", "Long memory (half-life 112 days)", off(lambda lp: replace(lp, half_life=112.0))),
    ]
    out: list[dict[str, Any]] = []
    base: dict[str, float] = {}
    for key, label, prm in variants:
        df = run(p, orig, prm)
        row: dict[str, Any] = {"key": key, "label": label}
        for level in LEVELS:
            d = df[(df["level"] == level) & (df["h"] == 14)]
            w = wape(d["pred"], d["rev"]) if len(d) else float("nan")
            row[level] = round(w, 4)
            if key == "full":
                base[level] = w
                row["naive7_" + level] = round(wape(d["naive7"], d["rev"]), 4) if len(d) else None
            else:
                row["delta_" + level] = round(w - base.get(level, w), 4)
        ev = df[(df["h"] == 14) & (df["event_share"] >= 0.2) & (df["level"] == "campaign")]
        row["campaign_event_windows"] = round(wape(ev["pred"], ev["rev"]), 4) if len(ev) else None
        out.append(row)
    return out
