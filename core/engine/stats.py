"""Small, dependency-light statistics used by the skills: weighted OLS with robust errors, bootstrap
ratio intervals, Benjamini-Hochberg. numpy only, so every number is reproducible without a model."""

from __future__ import annotations

import numpy as np


def ols(y, X, names, w=None) -> dict:
    """(Weighted) least squares with HC1 robust standard errors. Returns coef {name: b, se, lo, hi, p}, r2, n."""
    y, X = np.asarray(y, float), np.asarray(X, float)
    n, k = X.shape
    sw = np.sqrt(np.asarray(w, float) / np.mean(w)) if w is not None else np.ones(n)
    Xw, yw = X * sw[:, None], y * sw
    beta, *_ = np.linalg.lstsq(Xw, yw, rcond=None)
    resid = yw - Xw @ beta
    inv = np.linalg.pinv(Xw.T @ Xw)
    cov = inv @ ((Xw * resid[:, None] ** 2).T @ Xw) @ inv * n / max(n - k, 1)
    se = np.sqrt(np.clip(np.diag(cov), 0, None))
    r2 = 1 - (resid ** 2).sum() / ((yw - np.average(yw)) ** 2).sum()
    from math import erf, sqrt

    def p(z):
        return 2 * (1 - 0.5 * (1 + erf(abs(z) / sqrt(2))))

    coef = {nm: {"b": round(float(b), 4), "se": round(float(s), 4), "lo": round(float(b - 1.96 * s), 4),
                 "hi": round(float(b + 1.96 * s), 4), "p": round(p(b / s), 4) if s > 0 else None}
            for nm, b, s in zip(names, beta, se)}
    return {"n": int(n), "r2": round(float(r2), 3), "coef": coef, "_beta": beta, "_resid_sd": float(resid.std(ddof=min(k, n - 1)))}


def weighted_ratio_ci(num_in, den_in, num_out, den_out, reps: int = 1000, seed: int = 7, level: float = 0.9):
    """Bootstrap CI for (sum num_in / sum den_in) / (sum num_out / sum den_out), resampling rows (ads).
    Returns (ratio, lo, hi, p_two_sided_vs_1)."""
    rng = np.random.default_rng(seed)
    a, b, c, d = map(lambda x: np.asarray(x, float), (num_in, den_in, num_out, den_out))
    base = (a.sum() / b.sum()) / (c.sum() / d.sum())
    rs = []
    for _ in range(reps):
        i = rng.integers(0, len(a), len(a))
        j = rng.integers(0, len(c), len(c))
        if b[i].sum() > 0 and d[j].sum() > 0 and c[j].sum() > 0:
            rs.append((a[i].sum() / b[i].sum()) / (c[j].sum() / d[j].sum()))
    rs = np.array(rs)
    lo, hi = np.quantile(rs, [(1 - level) / 2, 1 - (1 - level) / 2])
    p = 2 * min((rs <= 1).mean(), (rs >= 1).mean())
    return float(base), float(lo), float(hi), float(min(p, 1.0))


def bh(pvals, q: float = 0.1):
    """Benjamini-Hochberg: returns a list of booleans (discovery at FDR q) in input order."""
    p = np.asarray(pvals, float)
    order = np.argsort(p)
    m = len(p)
    passed = np.zeros(m, bool)
    thresh = q * (np.arange(1, m + 1) / m)
    ok = p[order] <= thresh
    if ok.any():
        passed[order[: np.max(np.where(ok)[0]) + 1]] = True
    return passed.tolist()


def wcorr(x, y, w) -> float:
    x, y, w = (np.asarray(v, float) for v in (x, y, w))
    mx, my = np.average(x, weights=w), np.average(y, weights=w)
    cov = np.average((x - mx) * (y - my), weights=w)
    return float(cov / np.sqrt(np.average((x - mx) ** 2, weights=w) * np.average((y - my) ** 2, weights=w)))


def month_adjusted_index(df, key: str, unit: str, month: str = "month", spend: str = "spend", value: str = "purchase_value",
                         reps: int = 500, seed: int = 7, level: float = 0.9, min_units: int = 3):
    """How each group did against what the account earned in the same months.

    expected value of a row = its spend x the ROAS of ALL rows in that month. index = actual value / expected value,
    summed over the group's rows: 1.30 means 30% more value than an average rupee spent in the same months, so sale
    seasons and slow months cancel out. `month` may be a list of columns (e.g. ["month", "role"]) to compare
    like with like: then expected = spend x ROAS of the same month AND role. CI by resampling `unit` (ad set or ad) within the group. Returns a DataFrame:
    key, units, spend, value, roas, expected_roas, index, ci_lo, ci_hi, p (two-sided vs 1)."""
    import pandas as pd

    strata = [month] if isinstance(month, str) else list(month)
    d = df[list(dict.fromkeys([key, unit, *strata, spend, value]))].copy()
    d = d[d[spend] > 0]
    sums = d.groupby(strata)[[value, spend]].sum()
    mroas = (sums[value] / sums[spend]).rename("_r").reset_index()
    d = d.merge(mroas, on=strata, how="left")
    d["_exp"] = d[spend] * d["_r"]
    per = d.groupby([key, unit]).agg(v=(value, "sum"), e=("_exp", "sum"), s=(spend, "sum")).reset_index()
    rng = np.random.default_rng(seed)
    rows = []
    for k, g in per.groupby(key):
        if len(g) < min_units or g.e.sum() <= 0:
            continue
        v, e = g.v.values, g.e.values
        base = v.sum() / e.sum()
        bs = np.array([v[i].sum() / e[i].sum() for i in (rng.integers(0, len(g), len(g)) for _ in range(reps)) if e[i].sum() > 0])
        lo, hi = np.quantile(bs, [(1 - level) / 2, 1 - (1 - level) / 2])
        p = min(1.0, 2 * min((bs <= 1).mean(), (bs >= 1).mean()))
        rows.append({key: k, "units": len(g), "spend": float(g.s.sum()), "value": float(v.sum()), "roas": float(v.sum() / g.s.sum()),
                     "expected_roas": float(e.sum() / g.s.sum()), "index": float(base), "ci_lo": float(lo), "ci_hi": float(hi), "p": float(p)})
    return pd.DataFrame(rows)
