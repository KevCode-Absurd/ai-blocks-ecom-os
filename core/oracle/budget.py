"""How ROAS moves when a campaign's budget moves (PRD 19, layer L5).

Plain history overstates how well bigger budgets hold up: budgets get raised on campaigns that are already doing
well. So the budget curve is learned from the logged budget changes, each compared with the rest of its funnel
pool over the same days (difference in differences):

    y = log( campaign ROAS after / before )  -  log( pool ROAS after / before )
    x = log( campaign spend after / before )
    y = (b - 1) x            fitted through zero, weighted by spend, b shrunk toward a prior of 0.75

b = 1 means ROAS holds when spend rises; b = 0.7 means doubling spend lowers ROAS by about 19% (2^-0.3).
Marginal ROAS (what the next rupee earns) = b x average ROAS.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from core.oracle.panel import Panel

PRIOR_B, PRIOR_SD = 0.75, 0.15
WIN = 7


def budget_steps(p: Panel, t_max: int | None = None) -> pd.DataFrame:
    """One row per clean campaign budget change known by day t_max: 7 days before vs 7 days after."""
    g = p.grids.get("campaign")
    be = p.budget_events
    if g is None or be is None or be.empty:
        return pd.DataFrame()
    t_max = p.n_days - 1 if t_max is None else t_max
    ev = be.copy()
    ev["t"] = [p.day_index(d) if pd.Timestamp(d) >= p.days[0] else -1 for d in ev["date"]]
    ev = ev[(ev["t"] >= WIN) & (ev["t"] + WIN <= t_max)]
    rows: list[dict[str, Any]] = []
    by_c = ev.groupby("campaign_id")["t"].apply(list).to_dict()
    for r in ev.itertuples(index=False):
        c = str(r.campaign_id)
        i = g.index.get(c)
        if i is None:
            continue
        t = int(r.t)
        if any(0 < abs(o - t) <= WIN for o in by_c.get(r.campaign_id, [])):
            continue    # another change inside the window muddies it
        if abs(int(p.event_day[t - WIN : t].sum()) - int(p.event_day[t + 1 : t + 1 + WIN].sum())) >= 3:
            continue    # a sale on one side only would swamp the budget effect (the pool sees balanced sales too)
        b0, b1 = slice(t - WIN, t), slice(t + 1, t + 1 + WIN)
        s0, s1 = float(g.spend[i, b0].sum()), float(g.spend[i, b1].sum())
        r0, r1 = float(g.revenue[i, b0].sum()), float(g.revenue[i, b1].sum())
        if min(s0, s1) <= 0 or min(r0, r1) <= 0:
            continue
        pool = g.pool[i]
        m = np.array([q == pool for q in g.pool])
        m[i] = False
        ps0, ps1 = float(g.spend[m, b0].sum()), float(g.spend[m, b1].sum())
        pr0, pr1 = float(g.revenue[m, b0].sum()), float(g.revenue[m, b1].sum())
        if min(ps0, ps1, pr0, pr1) <= 0:
            continue
        rows.append({"campaign_id": c, "t": t, "date": p.days[t].date().isoformat(), "pool": pool,
                     "budget_step": float(r.new_budget or 0) / float(r.old_budget) - 1 if r.old_budget else None,
                     "x": math.log(s1 / s0), "y": math.log((r1 / s1) / (r0 / s0)) - math.log((pr1 / ps1) / (pr0 / ps0)),
                     "w": math.sqrt(min(s0, s1))})
    return pd.DataFrame(rows)


def elasticity(p: Panel, t_max: int | None = None) -> dict[str, Any]:
    """The budget curve exponent b with its evidence, learned only from changes known by t_max."""
    d = budget_steps(p, t_max)
    d = d[d["x"].abs() >= math.log(1.1)] if not d.empty else d      # only real spend moves (10%+)
    if d.empty or len(d) < 5:
        return {"b": PRIOR_B, "sd": PRIOR_SD, "n": int(len(d)), "source": "prior", "raw_b": None}
    x, y, w = d["x"].to_numpy(), d["y"].to_numpy(), d["w"].to_numpy()
    # robust: trim the wildest 5% of outcomes (single big orders) before the fit
    lo, hi = np.quantile(y, [0.05, 0.95])
    k = (y >= lo) & (y <= hi)
    x, y, w = x[k], y[k], w[k]
    slope = float(np.sum(w * x * y) / np.sum(w * x * x))
    resid = y - slope * x
    se = float(math.sqrt(np.sum((w * x * resid) ** 2)) / np.sum(w * x * x))     # robust (sandwich) standard error
    se = max(se, 0.02)
    raw_b = 1.0 + slope
    prec_d, prec_p = 1 / se**2, 1 / PRIOR_SD**2
    b = (raw_b * prec_d + PRIOR_B * prec_p) / (prec_d + prec_p)
    sd = math.sqrt(1 / (prec_d + prec_p))
    return {"b": round(float(np.clip(b, 0.3, 1.05)), 3), "sd": round(sd, 3), "n": int(len(x)),
            "raw_b": round(raw_b, 3), "raw_se": round(se, 3), "source": "budget changes vs pool"}


def roas_at(roas_now: float, spend_now: float, spend_new: float, b: float) -> float:
    if spend_now <= 0 or spend_new <= 0:
        return roas_now
    return roas_now * (spend_new / spend_now) ** (b - 1.0)
