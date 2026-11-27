"""How many results to keep, decided by the scores themselves instead of a fixed count.

    from core.engine.select import knee
    keep = knee([9.1, 8.7, 8.5, 3.2, 3.0, 2.9])   # -> 3

Kneedle on the scores sorted high to low: the knee is the point that sits furthest below the straight line from
the best score to the worst, i.e. where the scores stop being close to the top and fall into the long tail.
Everything above the knee is kept; the knee point is the first score of the tail. Flat score lists (nothing stands out) keep everything.
"""

from __future__ import annotations


def knee(scores: list[float]) -> int:
    """Number of top results to keep from `scores` (any order). 0 for an empty list."""
    s = sorted((float(x) for x in scores), reverse=True)
    n = len(s)
    if n <= 2:
        return n
    hi, lo = s[0], s[-1]
    if hi - lo <= 1e-12:
        return n
    best_i, best_gap = n - 1, 0.0
    for i, v in enumerate(s):
        x = i / (n - 1)
        y = (v - lo) / (hi - lo)
        gap = (1 - x) - y  # how far the curve sits below the chord from (0, 1) to (1, 0)
        if gap > best_gap:
            best_i, best_gap = i, gap
    return best_i if best_gap > 0 else n  # the knee point itself is the first score of the tail
