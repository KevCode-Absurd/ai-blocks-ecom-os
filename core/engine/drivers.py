"""What moves an outcome: one driver at a time (single regressions) and all drivers together (multiple regression),
on any table of rows (days, ad set-months, ads). numpy only, fixed seeds, so the same data gives the same numbers.

Outcome      always on the log scale (log ROAS, log gross profit per rupee, log daily gross profit), so every effect
             reads as "x times": 1.20x = 20% more, 0.80x = 20% less.
Driver kinds
    log      a positive amount (spend, CPM, frequency). Effect per doubling: 2**b. b is the elasticity.
    num      a rate or count (hook rate, discount depth). Effect per `step` (default: one spend-weighted standard
             deviation, stated in the output): exp(b * step).
    bool     yes/no. Effect of yes vs no: exp(b).
    cat      a label (weekday, funnel role). One effect per level vs the base level (the one with most weight).
             Levels with under `min_level_share` of the weight fold into "other".
Single       outcome ~ that driver alone. Says what the raw data shows, mixing in everything that travels with it.
Multiple     outcome ~ every driver together. Says what is left of each once the others are held level.
             share_of_explained: how much of the model's RÃ‚Â² each driver accounts for, by Shapley value over driver
             blocks (exact up to 10 blocks, 400 seeded permutations above that). Shares add to 1.
Ranges       90%, from resampling `cluster` units (weeks for days, ad sets for ad set-months, ads for ads), so rows
             that move together are not counted as independent evidence. p from the same resamples; "firm" survives
             a Benjamini-Hochberg false-discovery bar across every effect in that model.
Reading      alone_vs_together on each multiple-model row: "holds" (same direction, firm in both), "confounded"
             (firm alone, not firm or flipped together: it travels with something else), "masked" (only firm
             together), "neither".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from math import factorial

import numpy as np
import pandas as pd

from core.engine.stats import bh


@dataclass
class Driver:
    col: str
    kind: str                 # log | num | bool | cat
    label: str = ""
    step: float | None = None  # num only; None = one weighted SD
    step_label: str = ""
    levels: list[str] = field(default_factory=list)   # cat: filled by prepare()
    base: str = ""


def _wsd(x: np.ndarray, w: np.ndarray) -> float:
    m = np.average(x, weights=w)
    return float(np.sqrt(np.average((x - m) ** 2, weights=w)))


def prepare(d: pd.DataFrame, drivers: list[Driver], w: np.ndarray, min_level_share: float = 0.05,
            min_rows: int = 5) -> list[Driver]:
    """Drop drivers that do not vary; settle cat levels, base and num steps."""
    keep = []
    for dv in drivers:
        if dv.col not in d:
            continue
        s = d[dv.col]
        dv.label = dv.label or dv.col.replace("_", " ")
        if dv.kind == "log":
            if (s.dropna() <= 0).any() or s.nunique() < 3:
                continue
        elif dv.kind == "num":
            x = s.astype(float).values
            if np.nanstd(x) == 0 or s.nunique() < 3:
                continue
            if dv.step is None:
                dv.step = _wsd(x, w)
                dv.step_label = dv.step_label or f"one typical step ({dv.step:.3g})"
        elif dv.kind == "bool":
            x = s.astype(float)
            n1 = int(x.sum())
            if n1 < min_rows or len(x) - n1 < min_rows:
                continue
        elif dv.kind == "cat":
            lab = s.astype(str)
            share = pd.Series(w, index=d.index).groupby(lab).sum() / w.sum()
            counts = lab.value_counts()
            big = [k for k in share.sort_values(ascending=False).index if share[k] >= min_level_share and counts[k] >= min_rows]
            if not big or (len(big) == 1 and share.drop(big).sum() < min_level_share):
                continue
            dv.base = big[0]
            dv.levels = big[1:] + (["other"] if share.drop(big).sum() >= min_level_share else [])
            if not dv.levels:
                continue
        keep.append(dv)
    return keep


def block(d: pd.DataFrame, dv: Driver) -> tuple[np.ndarray, list[str]]:
    s = d[dv.col]
    if dv.kind == "log":
        return np.log(s.astype(float).values)[:, None], [dv.label]
    if dv.kind in ("num", "bool"):
        return s.astype(float).values[:, None], [dv.label]
    lab = s.astype(str)
    named = set([dv.base] + [x for x in dv.levels if x != "other"])
    lab = lab.where(lab.isin(named), "other")
    return np.column_stack([(lab == lv).astype(float).values for lv in dv.levels]), [f"{dv.label}={lv}" for lv in dv.levels]


def _fit(y, X, w):
    sw = np.sqrt(w / w.mean())
    beta, *_ = np.linalg.lstsq(X * sw[:, None], y * sw, rcond=None)
    return beta


def _r2(y, X, w) -> float:
    beta = _fit(y, X, w)
    r = y - X @ beta
    my = np.average(y, weights=w)
    return float(1 - np.average(r ** 2, weights=w) / np.average((y - my) ** 2, weights=w))


def _times(dv: Driver, b: float, scale: str = "log") -> float:
    """log outcome: the multiplier per doubling / step / yes. linear outcome: the change in the outcome's own units."""
    if scale == "linear":
        if dv.kind == "log":
            return float(b * np.log(2))
        if dv.kind == "num":
            return float(b * dv.step)
        return float(b)
    if dv.kind == "log":
        return float(2 ** b)
    if dv.kind == "num":
        return float(np.exp(b * dv.step))
    return float(np.exp(b))


def adj_r2(r2: float, n: int, k: int) -> float | None:
    """Adjusted R²: R² after paying for each driver column (k, without the constant)."""
    return None if n - k - 1 <= 0 else round(1 - (1 - r2) * (n - 1) / (n - k - 1), 3)


def holdout_r2(y, X, w, clusters, folds: int = 5, seed: int = 17) -> float | None:
    """R² on rows the model did not see: whole clusters (weeks, campaigns, ads) held out in turn. A driver set that
    only fits noise scores near or under zero here even when its in-sample R² looks good."""
    ids = np.unique(clusters)
    if len(ids) < folds:
        return None
    rng = np.random.default_rng(seed)
    fold_of = dict(zip(ids, rng.permutation(len(ids)) % folds))
    f = np.array([fold_of[c] for c in clusters])
    pred = np.full(len(y), np.nan)
    for k in range(folds):
        tr, te = f != k, f == k
        if np.linalg.matrix_rank(X[tr]) < X.shape[1] or not te.any():
            continue
        pred[te] = X[te] @ _fit(y[tr], X[tr], w[tr])
    ok = ~np.isnan(pred)
    if ok.sum() < 10:
        return None
    my = np.average(y[ok], weights=w[ok])
    return round(float(1 - np.average((y[ok] - pred[ok]) ** 2, weights=w[ok]) / np.average((y[ok] - my) ** 2, weights=w[ok])), 3)


def _per(dv: Driver, name: str) -> str:
    if dv.kind == "log":
        return f"doubling {dv.label}"
    if dv.kind == "num":
        return f"{dv.label} up by {dv.step_label}"
    if dv.kind == "bool":
        return f"{dv.label}: yes vs no"
    return f"{dv.label}: {name.split('=', 1)[1]} vs {dv.base}"


def _boot(y, X, w, clusters, reps, seed):
    rng = np.random.default_rng(seed)
    ids, inv = np.unique(clusters, return_inverse=True)
    rows_of = [np.where(inv == k)[0] for k in range(len(ids))]
    B = []
    for _ in range(reps):
        pick = rng.integers(0, len(ids), len(ids))
        i = np.concatenate([rows_of[k] for k in pick])
        Xi = X[i]
        if np.linalg.matrix_rank(Xi) < X.shape[1]:
            continue
        B.append(_fit(y[i], Xi, w[i]))
    return np.array(B)


def _rows(dvs_cols, beta, B, model: str, r2: float | None, n: int, scale: str = "log") -> list[dict]:
    out = []
    for dv, j, name in dvs_cols:
        b = float(beta[j])
        col = B[:, j] if len(B) else np.array([b])
        lo, hi = np.percentile(col, [5, 95])
        p = float(min(1.0, 2 * min((col <= 0).mean(), (col >= 0).mean()))) if len(B) else 1.0
        key = "change" if scale == "linear" else "times"
        nd = 2 if scale == "linear" else 3
        out.append({"model": model, "driver": dv.label, "col": dv.col, "term": name, "kind": dv.kind, "per": _per(dv, name),
                    "b": round(b, 6), key: round(_times(dv, b, scale), nd), f"{key}_lo90": round(_times(dv, float(lo), scale), nd),
                    f"{key}_hi90": round(_times(dv, float(hi), scale), nd), "p_boot": round(p, 4), "r2": r2, "n": n})
    return out


def shapley(y, blocks: list[np.ndarray], w, perms: int = 400, seed: int = 13) -> list[float]:
    """Each block's share of the full model's RÃ‚Â² (Shapley value), normalised to sum to 1."""
    k = len(blocks)
    const = np.ones((len(y), 1))
    cache: dict[frozenset, float] = {}

    def r2(S):
        S = frozenset(S)
        if S not in cache:
            cache[S] = 0.0 if not S else _r2(y, np.column_stack([const] + [blocks[i] for i in sorted(S)]), w)
        return cache[S]

    phi = np.zeros(k)
    if k <= 10:
        for i in range(k):
            others = [j for j in range(k) if j != i]
            for size in range(k):
                wt = factorial(size) * factorial(k - size - 1) / factorial(k)
                for S in combinations(others, size):
                    phi[i] += wt * (r2(set(S) | {i}) - r2(S))
    else:
        rng = np.random.default_rng(seed)
        for _ in range(perms):
            order, S = rng.permutation(k), set()
            for i in order:
                before = r2(S)
                S.add(int(i))
                phi[i] += r2(S) - before
        phi /= perms
    phi = np.clip(phi, 0, None)
    return (phi / phi.sum()).tolist() if phi.sum() > 0 else [0.0] * k


def analyse(d: pd.DataFrame, outcome: str, drivers: list[Driver], weight: str | None = None, cluster: str | None = None,
            reps: int = 500, fdr: float = 0.10, seed: int = 11, min_level_share: float = 0.05, scale: str = "log") -> dict:
    """Single and multiple regressions of log(outcome) (scale="log", effects as "times") or of the outcome itself
    (scale="linear", for outcomes that can be negative such as gross profit; effects as "change" in its units) on
    `drivers`. Rows with a missing driver (and, on the log scale, a non-positive outcome) are dropped and counted.
    Every model reports R², adjusted R² and, for the multiple model, R² on held-out clusters."""
    if scale not in ("log", "linear"):
        raise ValueError("scale is log or linear")
    d = d.copy()
    n0 = len(d)
    d = d[d[outcome] > 0] if scale == "log" else d[d[outcome].notna()]
    drivers = [dv for dv in drivers if dv.col in d and d[dv.col].notna().mean() >= 0.8]   # mostly-missing drivers sit out
    d = d.dropna(subset=[dv.col for dv in drivers])
    w = d[weight].astype(float).values if weight else np.ones(len(d))
    d, w = d[w > 0].reset_index(drop=True), w[w > 0]
    if len(d) < 30:
        return {"status": f"too few rows ({len(d)} of 30)", "rows": len(d)}
    dvs = prepare(d, [Driver(**{**dv.__dict__, "levels": [], "base": ""}) for dv in drivers], w, min_level_share)
    if not dvs:
        return {"status": "no driver varies", "rows": len(d)}
    y = np.log(d[outcome].astype(float).values) if scale == "log" else d[outcome].astype(float).values
    cl = d[cluster].astype(str).values if cluster else np.arange(len(d)).astype(str)
    const = np.ones((len(d), 1))
    blocks = [block(d, dv) for dv in dvs]

    single = []
    for k, (dv, (Xb, names)) in enumerate(zip(dvs, blocks)):
        X = np.column_stack([const, Xb])
        beta = _fit(y, X, w)
        B = _boot(y, X, w, cl, reps, seed + k)
        r2s = round(_r2(y, X, w), 3)
        rows_k = _rows([(dv, j + 1, nm) for j, nm in enumerate(names)], beta, B, "single", r2s, len(d), scale)
        for r in rows_k:
            r["r2_adj"] = adj_r2(r2s, len(d), Xb.shape[1])
        single += rows_k
    for r, f in zip(single, bh([r["p_boot"] for r in single], fdr)):
        r["firm"] = bool(f)

    X = np.column_stack([const] + [b for b, _ in blocks])
    while np.linalg.matrix_rank(X) < X.shape[1] and len(dvs) > 1:      # drop the last driver that makes it singular
        dvs, blocks = dvs[:-1], blocks[:-1]
        X = np.column_stack([const] + [b for b, _ in blocks])
    beta = _fit(y, X, w)
    B = _boot(y, X, w, cl, reps, seed + 100)
    full_r2 = round(_r2(y, X, w), 3)
    cols, j = [], 1
    for dv, (Xb, names) in zip(dvs, blocks):
        for nm in names:
            cols.append((dv, j, nm))
            j += 1
    multiple = _rows(cols, beta, B, "multiple", full_r2, len(d), scale)
    for r, f in zip(multiple, bh([r["p_boot"] for r in multiple], fdr)):
        r["firm"] = bool(f)
    shares = dict(zip([dv.label for dv in dvs], shapley(y, [b for b, _ in blocks], w)))
    vif = {}
    for dv, (Xb, names) in zip(dvs, blocks):
        if Xb.shape[1] == 1 and len(dvs) > 1:
            others = np.column_stack([const] + [b for (o, (b, _)) in zip(dvs, blocks) if o is not dv])
            r2o = _r2(Xb[:, 0], others, w)
            vif[dv.label] = round(1 / max(1 - r2o, 1e-6), 2)
    s_by = {r["term"]: r for r in single}
    for r in multiple:
        s = s_by.get(r["term"])
        r["share_of_explained"] = round(shares.get(r["driver"], 0.0), 3)
        r["vif"] = vif.get(r["driver"])
        if s is None:
            r["alone_vs_together"] = "neither"
            continue
        same = np.sign(s["b"]) == np.sign(r["b"])
        r["single_times"] = s.get("times", s.get("change"))
        r["alone_vs_together"] = ("holds" if s["firm"] and r["firm"] and same else
                                  "confounded" if s["firm"] and (not r["firm"] or not same) else
                                  "masked" if r["firm"] else "neither")
    return {"status": "OK", "rows": len(d), "rows_dropped": n0 - len(d),
            "outcome": f"log {outcome}" if scale == "log" else outcome, "scale": scale,
            "weight": weight or "equal", "cluster": cluster or "row", "r2": full_r2,
            "r2_adj": adj_r2(full_r2, len(d), X.shape[1] - 1), "r2_holdout": holdout_r2(y, X, w, cl),
            "columns": X.shape[1] - 1,
            "drivers": [dv.label for dv in dvs],
            "bases": {dv.label: dv.base for dv in dvs if dv.kind == "cat"},
            "steps": {dv.label: dv.step_label for dv in dvs if dv.kind == "num"},
            "share_of_explained": {k: round(v, 3) for k, v in shares.items()},
            "single": single, "multiple": multiple}
