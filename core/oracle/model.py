"""The Oracle's layered forecast (PRD 19, section 6). Pure numpy, vectorised over every entity of a level.

`forecast(panel, t, horizon, params)` answers: standing on day index t, with only days 0..t known, what ROAS will
each entity earn over days t+1..t+horizon, for a given daily spend? Layers:

  L0 naive        last 7 and 28 days ROAS (yardsticks)
  L2 recency      exponentially weighted revenue / spend, half-life h days
     shrinkage    thin entities borrow from their parent: ad -> ad set -> campaign -> funnel pool
  L3 calendar     sale and festival days get the pool's learned event lift (base is fitted on normal days)
  L4 fatigue      ads wear out with age: ((1 + age_mid/tau) / (1 + age_now/tau)) ^ -delta
  L5 budget       diminishing returns: roas x (daily spend / recent daily spend) ^ (b - 1)

Nothing reads a column after t. The calendar for the forecast window is the published sales calendar (planned).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np

from core.oracle.panel import POOLS, Grid, Panel

EPS = 1e-9


@dataclass(frozen=True)
class LevelParams:
    half_life: float = 14.0     # days; how fast the past goes stale
    k_days: float = 7.0         # prior strength, in days of a typical entity's spend; 0 = no shrinkage
    events: float = 1.0         # 0 = calendar layer off
    delta: float = 0.0          # fatigue strength (ads); 0 = off
    tau: float = 14.0           # fatigue time scale
    b: float = 0.8              # budget curve exponent; 1 = no diminishing returns


@dataclass(frozen=True)
class Params:
    campaign: LevelParams = LevelParams()
    adset: LevelParams = LevelParams()
    ad: LevelParams = LevelParams(delta=0.2)
    pool_half_life: float = 56.0

    def level(self, level: str) -> LevelParams:
        return getattr(self, level)

    def with_level(self, level: str, lp: LevelParams) -> Params:
        return replace(self, **{level: lp})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any] | None) -> Params:
        if not d:
            return Params()
        def lp(x: Any) -> LevelParams:
            return LevelParams(**{k: float(v) for k, v in (x or {}).items() if k in LevelParams.__dataclass_fields__})
        return Params(campaign=lp(d.get("campaign")), adset=lp(d.get("adset")), ad=lp(d.get("ad")),
                      pool_half_life=float(d.get("pool_half_life", 56.0)))


def _w(t: int, h: float) -> np.ndarray:
    age = t - np.arange(t + 1, dtype=float)
    return np.power(0.5, age / max(h, 0.5))


def _wsum(m: np.ndarray, t: int, w: np.ndarray) -> np.ndarray:
    return m[:, : t + 1] @ w


@dataclass
class State:
    """What the model knows about each entity of a level at origin t."""
    roas: np.ndarray        # L2 (+L3 base) estimate, before window layers
    spend7: np.ndarray      # last 7 days spend
    rev7: np.ndarray
    spend28: np.ndarray
    rev28: np.ndarray
    age: np.ndarray         # days since first spend (as of t)
    live: np.ndarray        # spent in the last 7 days
    wspend: np.ndarray      # decayed spend (evidence weight)


def pool_roas(p: Panel, t: int, h: float, normal_only: bool) -> dict[str, float]:
    g = p.grids["campaign"]
    w = _w(t, h)
    if normal_only:
        w = w * (~p.event_day[: t + 1])
    s, r = _wsum(g.spend, t, w), _wsum(g.revenue, t, w)
    out: dict[str, float] = {}
    tot_s, tot_r = float(s.sum()), float(r.sum())
    for pool in POOLS:
        m = np.array([q == pool for q in g.pool])
        ps, pr = float(s[m].sum()), float(r[m].sum())
        out[pool] = pr / ps if ps > 0 else (tot_r / tot_s if tot_s > 0 else 0.0)
    return out


def event_lift(p: Panel, t: int) -> dict[str, float]:
    """Each pool's ROAS on sale and festival days vs normal days, from history up to t, shrunk toward 1."""
    g = p.grids["campaign"]
    ev = p.event_day[: t + 1]
    w = _w(t, 365.0)
    out: dict[str, float] = {}
    n_ev = float(ev.sum())
    for pool in POOLS:
        m = np.array([q == pool for q in g.pool])
        if not m.any() or n_ev < 3:
            out[pool] = 1.0
            continue
        s = g.spend[m, : t + 1].sum(axis=0) * w
        r = g.revenue[m, : t + 1].sum(axis=0) * w
        se, re_ = float(s[ev].sum()), float(r[ev].sum())
        sn, rn = float(s[~ev].sum()), float(r[~ev].sum())
        if se <= 0 or sn <= 0 or rn <= 0:
            out[pool] = 1.0
            continue
        raw = (re_ / se) / (rn / sn)
        trust = n_ev / (n_ev + 14.0)
        out[pool] = float(np.clip(1.0 + (raw - 1.0) * trust, 0.5, 2.5))
    return out


def level_state(p: Panel, level: str, t: int, lp: LevelParams, parent_roas: np.ndarray) -> State:
    g = p.grids[level]
    w = _w(t, lp.half_life)
    if lp.events > 0:
        w = w * (~p.event_day[: t + 1])     # fit the base on normal days; the calendar layer adds events back
    ws, wr = _wsum(g.spend, t, w), _wsum(g.revenue, t, w)
    lo7, lo28 = max(0, t - 6), max(0, t - 27)
    s7, r7 = g.spend[:, lo7 : t + 1].sum(axis=1), g.revenue[:, lo7 : t + 1].sum(axis=1)
    s28, r28 = g.spend[:, lo28 : t + 1].sum(axis=1), g.revenue[:, lo28 : t + 1].sum(axis=1)
    live = s7 > 0
    typical = float(np.median(s7[live] / 7.0)) if live.any() else 0.0
    k = lp.k_days * typical
    roas = (wr + k * parent_roas) / np.maximum(ws + k, EPS)
    roas = np.where(ws + k > 0, roas, parent_roas)
    first = g.first_day
    age = np.where((first >= 0) & (first <= t), t - first + 1, 0).astype(float)
    return State(roas=roas, spend7=s7, rev7=r7, spend28=s28, rev28=r28, age=age, live=live, wspend=ws)


def states(p: Panel, t: int, params: Params) -> dict[str, State]:
    """Top-down: funnel pool -> campaign -> ad set -> ad, each level shrunk toward its parent."""
    normal_only = params.campaign.events > 0
    pools = pool_roas(p, t, params.pool_half_life, normal_only)
    out: dict[str, State] = {}
    cg = p.grids["campaign"]
    out["campaign"] = level_state(p, "campaign", t, params.campaign, np.array([pools[q] for q in cg.pool]))
    for level, up in (("adset", "campaign"), ("ad", "adset")):
        g, ug = p.grids[level], p.grids[up]
        ust = out[up]
        par = np.array([ust.roas[ug.index[e]] if e in ug.index else pools[q] for e, q in zip(g.parent, g.pool)])
        out[level] = level_state(p, level, t, params.level(level), par)
    return out


def window_factor(p: Panel, g: Grid, st: State, t: int, horizon: int, lp: LevelParams,
                  lifts: dict[str, float], daily_spend: np.ndarray | None, event_share: float | None = None,
                  start_offset: int = 1, b_override: float | None = None) -> np.ndarray:
    """L3 calendar x L4 fatigue x L5 budget, for the window t+start_offset .. t+start_offset+horizon-1.
    `event_share` comes from the published calendar for live forecasts (days past the panel's end)."""
    f = np.ones(len(g.ids))
    if lp.events > 0:
        if event_share is None:
            win = p.event_day[t + 1 : t + 1 + horizon]
            share = float(win.mean()) if len(win) else 0.0
        else:
            share = event_share
        if share > 0:
            lift = np.array([lifts.get(q, 1.0) for q in g.pool])
            f = f * (1.0 + lp.events * share * (lift - 1.0))
    if lp.delta > 0:
        now = np.maximum(st.age - np.minimum(lp.half_life, st.age) / 2.0, 0.0)
        mid = st.age + start_offset - 1 + horizon / 2.0
        f = f * np.power((1.0 + mid / lp.tau) / (1.0 + now / lp.tau), -lp.delta)
    b = lp.b if b_override is None else b_override
    if daily_spend is not None and b != 1.0:
        recent = st.spend7 / 7.0
        ratio = np.where(recent > 0, daily_spend / np.maximum(recent, EPS), 1.0)
        f = f * np.power(np.clip(ratio, 0.2, 5.0), b - 1.0)
    return f


def forecast(p: Panel, t: int, horizon: int, params: Params, level: str,
             daily_spend: np.ndarray | None = None, sts: dict[str, State] | None = None,
             event_share: float | None = None, start_offset: int = 1,
             b_override: float | None = None) -> tuple[np.ndarray, State]:
    """Predicted ROAS for every entity of `level` over the window at `daily_spend` (None = recent spend)."""
    sts = sts or states(p, t, params)
    st = sts[level]
    lp = params.level(level)
    lifts = event_lift(p, t) if lp.events > 0 else {}
    f = window_factor(p, p.grids[level], st, t, horizon, lp, lifts, daily_spend, event_share, start_offset, b_override)
    return st.roas * f, st


def own_weight(p: Panel, t: int, params: Params, level: str, st: State) -> np.ndarray:
    """Share of the estimate that comes from the entity's own data (the rest is borrowed from its parent)."""
    lp = params.level(level)
    live = st.live
    typical = float(np.median(st.spend7[live] / 7.0)) if live.any() else 0.0
    k = lp.k_days * typical
    return st.wspend / np.maximum(st.wspend + k, EPS)


def naive(st: State, days: int = 7) -> np.ndarray:
    s, r = (st.spend7, st.rev7) if days == 7 else (st.spend28, st.rev28)
    return np.where(s > 0, r / np.maximum(s, EPS), 0.0)
