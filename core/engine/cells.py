"""Cell tables: how a group (an audience type, a creative element, a combination of them) earned against what the
same rupees were expected to earn, with a resampled 90% range and a false-discovery flag. numpy and pandas only.

Each input row carries spend, value and `expected` (spend x the ROAS of its comparison group: the same month,
the same age-gender segment, the same placement...). A cell's index = sum(value) / sum(expected): 1.30 means
30% more than its comparison group earned per rupee. Rows are resampled by `unit` (ad or ad set), so one huge
ad cannot make a cell look firm on its own.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.engine.stats import bh
from core.engine import currency as _cur


def _index(v: np.ndarray, e: np.ndarray) -> float | None:
    s = e.sum()
    return float(v.sum() / s) if s > 0 else None


def cell_table(df: pd.DataFrame, dims: list[str], unit: str, min_spend: float, min_units: int = 3,
               reps: int = 600, seed: int = 7, fdr: float = 0.1) -> pd.DataFrame:
    """One row per combination of `dims` with spend >= min_spend and at least min_units units."""
    rng = np.random.default_rng(seed)
    rows = []
    d = df.dropna(subset=dims)
    for key, g in d.groupby(dims, observed=True):
        key = key if isinstance(key, tuple) else (key,)
        u = g.groupby(unit)[["spend", "value", "expected", "purchases"]].sum()
        sp = float(u.spend.sum())
        if sp < min_spend or len(u) < min_units or u.expected.sum() <= 0:
            continue
        if u.purchases.sum() < 3 or (u.purchases > 0).sum() < 2:      # one ad's sales cannot make a pattern
            continue
        v, e = u.value.to_numpy(float), u.expected.to_numpy(float)
        idx = _index(v, e)
        draws = []
        for _ in range(reps):
            i = rng.integers(0, len(u), len(u))
            x = _index(v[i], e[i])
            if x is not None:
                draws.append(x)
        draws = np.asarray(draws)
        if len(draws) and draws.std() == 0:
            continue
        lo, hi = (float(np.percentile(draws, 5)), float(np.percentile(draws, 95))) if len(draws) else (None, None)
        p = float(min(1.0, 2 * min((draws <= 1).mean(), (draws >= 1).mean()))) if len(draws) else 1.0
        rows.append({**dict(zip(dims, key)), "units": len(u), "spend": round(sp), "value": round(float(v.sum())),
                     "purchases": float(u.purchases.sum()), "roas": round(float(v.sum() / sp), 2) if sp else None,
                     "index": round(idx, 3) if idx is not None else None,
                     "ci90_lo": round(lo, 3) if lo is not None else None, "ci90_hi": round(hi, 3) if hi is not None else None, "p": round(p, 4)})
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out["firm"] = np.asarray(bh(out.p.values, fdr)) & ((out.ci90_lo > 1) | (out.ci90_hi < 1)).to_numpy()
    out["share_of_spend"] = (out.spend / out.spend.sum()).round(4)
    return out.sort_values("spend", ascending=False).reset_index(drop=True)


def expected_by(df: pd.DataFrame, keys: list[str]) -> pd.Series:
    """spend x the ROAS of each row's comparison group (rows with the same `keys`)."""
    g = df.groupby(keys, observed=True)[["spend", "value"]].transform("sum")
    ref = (g.value / g.spend.replace(0, np.nan)).fillna(0)
    return df.spend * ref


def say(r: dict, dims: list[str]) -> str:
    """'women 45+, video, Reels: index 1.40 (1.10-1.70), 32 ads, ₹4.2L spend'."""
    label = ", ".join(str(r[d]) for d in dims)
    if not _cur.is_inr():   # another currency: "$42,000 spend" ("$1.2M"); INR below exactly as always
        return (f"{label}: index {r['index']:.2f} ({r['ci90_lo']:.2f}-{r['ci90_hi']:.2f}), {r['units']} units, "
                f"{_cur.money(r['spend'])} spend, ROAS {r['roas']}")
    return (f"{label}: index {r['index']:.2f} ({r['ci90_lo']:.2f}-{r['ci90_hi']:.2f}), {r['units']} units, "
            f"₹{r['spend'] / 1e5:.1f}L spend, ROAS {r['roas']}")
