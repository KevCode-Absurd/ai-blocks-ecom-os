"""Budget response curves ("incrementality"): as a campaign's daily budget goes up, how fast does its ROAS fall, and
where should the next rupee go.

The model, per campaign
- Daily revenue = a * spend^b with 0.05 <= b <= 1. b = 1 means ROAS stays the same as you scale; a smaller b means
  ROAS falls faster. ROAS(s) = a * s^(b-1); marginal ROAS (what the next rupee earns) = a * b * s^(b-1).
- Fitted on the campaign's own non-sale days only: each point is a 7-day rolling window (daily spend = spend_7d / 7,
  daily revenue = revenue_7d / 7) that the campaign was live on all 7 days and that holds no sale day. The 7-day
  window tames lumpy orders (one jewellery order can be ₹1-8L).
- b comes from a log-log least-squares slope on the windows with revenue, clipped to [0.05, 1.0]. It is then shrunk
  toward the pooled account b with weight w = n_days / (n_days + 60) on the campaign's own slope:
  b = w * b_own + (1 - w) * b_pooled. So 20 days of data move b a quarter of the way, 180 days three quarters.
- With fewer than 21 usable days, or a spend spread (max / min of the windows) under 1.5, the campaign's own slope
  says nothing about scaling: b is the pooled b and fit.source = "pooled".
- Pooled b: the same log-log slope on every campaign's windows together, with campaign fixed effects (each
  campaign's logs are demeaned, so only within-campaign spend changes count).
- The level a is a ratio estimator on the most recent LEVEL_DAYS usable windows (zero-revenue windows included):
  a = sum(revenue) / sum(spend^b). That keeps the curve's level unbiased by the lumpy orders and current.

Honesty: a walk-forward holdout per campaign with >= 60 usable days (fit on all but the last 30, with a 7-day gap so
no raw day is shared, predict the last 30) reports MAPE against a naive "ROAS stays at the last 30 days" forecast and
whether the curve called the direction of the ROAS change. Nothing in a fit ever looks past its own last day.

Money: gross profit at break-even, gp(s) = revenue(s) / be - spend, the repo's convention (core/sim/engine.py).

    curves(sim)                     -> per campaign curve, best level, optimal spend, verdict and why
    plan(sim, 20000)                -> where an extra ₹20K/day should go (or which campaigns give it up)
    plan(sim, 0, pause=["123"])     -> pause 123 and move its money to the campaigns that lose the least ROAS

Pure functions on a Sim (needs .panel, .be, .rules0). Deterministic numpy; no model calls, no randomness.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.sim.engine import csum, roll
from core.engine import currency as _cur

B_MIN, B_MAX = 0.05, 1.0
MIN_DAYS = 21            # usable windows needed for a campaign's own slope
MIN_SPREAD = 1.5         # max / min daily spend across those windows
SHRINK_K = 60            # w = n / (n + SHRINK_K) on the campaign's own slope
LEVEL_DAYS = 30          # the level a is set on this many most recent usable windows (30 tested best on brand-01)
HOLDOUT_MIN, HOLDOUT_TEST, HOLDOUT_GAP = 60, 30, 7
N_POINTS = 24


# ---------------------------------------------------------------- small helpers

def rupees(x: float) -> str:
    """₹20K, ₹1.5L, ₹850 (Indian lakh above ₹1L). Another currency: its own symbol and units ($20,000, $1.5M)."""
    x = float(x)
    if not _cur.is_inr():
        return _cur.money(x)
    if abs(x) >= 1e5:
        return f"₹{x / 1e5:.1f}L".replace(".0L", "L")
    if abs(x) >= 1e3:
        return f"₹{x / 1e3:.1f}K".replace(".0K", "K")
    return f"₹{x:.0f}"


def _r(x, nd=2):
    return None if x is None or not np.isfinite(x) else round(float(x), nd)


def _i(x):
    return None if x is None or not np.isfinite(x) else int(round(float(x)))


def rev(a: float, b: float, s):
    return a * np.power(np.maximum(s, 0.0), b)


def roas_at(a: float, b: float, s):
    s = np.maximum(np.asarray(s, float), 1e-9)
    return a * np.power(s, b - 1.0)


def marginal_at(a: float, b: float, s):
    return b * roas_at(a, b, s)


def _window(p, frm, to) -> tuple[int, int]:
    b = p.idx(to) if to else len(p.dates) - 1
    a = p.idx(frm) if frm else p.idx(p.dates[b] - pd.Timedelta(days=364))
    return a, b


def _series(p, a: int, b: int):
    """s7, v7: daily spend and revenue as 7-day averages ending on each day; ok: usable windows inside [a, b]."""
    S, V = p.S, p.V
    s7, v7 = roll(csum(S), 7) / 7.0, roll(csum(V), 7) / 7.0
    live7 = roll(csum((S > 0).astype(float)), 7) >= 7 - 1e-9
    promo7 = roll(csum(np.asarray(p.promo, float)), 7) > 0
    T = S.shape[1]
    inwin = np.zeros(T, bool)
    inwin[max(a, 6):b + 1] = True
    ok = live7 & ~promo7[None, :] & inwin[None, :]
    return s7, v7, ok


def _slope(x: np.ndarray, y: np.ndarray) -> float | None:
    dx = x - x.mean()
    den = float((dx * dx).sum())
    return None if den <= 1e-12 else float((dx * (y - y.mean())).sum() / den)


def pooled_b(s7: np.ndarray, v7: np.ndarray, ok: np.ndarray) -> float:
    """Log-log slope on every campaign's usable windows with revenue, campaign fixed effects (demeaned logs)."""
    m = ok & (v7 > 0) & (s7 > 0)
    num = den = 0.0
    for c in np.where(m.sum(1) >= 2)[0]:
        x, y = np.log(s7[c, m[c]]), np.log(v7[c, m[c]])
        dx = x - x.mean()
        num += float((dx * (y - y.mean())).sum())
        den += float((dx * dx).sum())
    return float(np.clip(num / den, B_MIN, B_MAX)) if den > 1e-12 else 1.0


def _level(s: np.ndarray, v: np.ndarray, b: float) -> float:
    s, v = s[-LEVEL_DAYS:], v[-LEVEL_DAYS:]
    d = float(np.power(s, b).sum())
    return float(v.sum()) / d if d > 0 else 0.0


def fit_one(s: np.ndarray, v: np.ndarray, b_pool: float) -> dict:
    """s, v: the campaign's usable windows (daily spend and revenue, oldest first). See the module docstring."""
    n = int(len(s))
    out = {"a": 0.0, "b": b_pool, "b_own": None, "source": "pooled", "days": n, "r2": None,
           "spread": _r(s.max() / s.min()) if n and s.min() > 0 else None}
    if n == 0:
        return out
    pos = v > 0
    spread = s.max() / s.min() if s.min() > 0 else 0.0
    b = b_pool
    if n >= MIN_DAYS and spread >= MIN_SPREAD and pos.sum() >= 10:
        k = _slope(np.log(s[pos]), np.log(v[pos]))
        if k is not None:
            b_own = float(np.clip(k, B_MIN, B_MAX))
            w = n / (n + SHRINK_K)
            b = float(np.clip(w * b_own + (1 - w) * b_pool, B_MIN, B_MAX))
            out.update(b_own=round(b_own, 3), source="own")
    a = _level(s, v, b)
    out.update(a=a, b=b)
    if pos.sum() >= 3 and a > 0:          # r2 of the log-log line at this b (its own intercept on these days)
        x, y = np.log(s[pos]), np.log(v[pos])
        e = y - (y - b * x).mean() - b * x
        tot = float(((y - y.mean()) ** 2).sum())
        out["r2"] = _r(1 - float((e * e).sum()) / tot) if tot > 0 else None
    return out


# ---------------------------------------------------------------- the model on a window

def _model(sim, frm=None, to=None) -> dict:
    p = sim.panel
    a, b = _window(p, frm, to)
    s7, v7, ok = _series(p, a, b)
    bp = pooled_b(s7, v7, ok)
    eff = float(sim.rules0["money"].get("move_efficiency", 0.8))
    S, V = p.S, p.V
    live = S[:, b] > 0
    spent = S[:, a:b + 1].sum(1) > 0
    fits = {}
    for c in np.where(spent | live)[0]:
        m = ok[c]
        f = fit_one(s7[c, m], v7[c, m], bp)
        if f["days"] == 0 or f["a"] <= 0:          # no usable window: level from every 7-day window it spent in
            mm = (s7[c, a:b + 1] > 0) & ~(roll(csum(np.asarray(p.promo, float)), 7)[a:b + 1] > 0)
            ss, vv = s7[c, a:b + 1][mm], v7[c, a:b + 1][mm]
            if len(ss):
                f["a"] = _level(ss, vv, bp)
            f["b"], f["source"] = bp, "pooled"
        days_s = s7[c, m] if m.any() else s7[c, a:b + 1][s7[c, a:b + 1] > 0]
        f["lo"] = float(days_s.min()) if len(days_s) else 0.0
        f["hi"] = float(days_s.max()) if len(days_s) else 0.0
        f["spend_now"] = float(S[c, max(0, b - 6):b + 1].mean())
        s14 = float(S[c, max(0, b - 13):b + 1].sum())
        f["roas_now"] = float(V[c, max(0, b - 13):b + 1].sum()) / s14 if s14 > 0 else None
        f["live"] = bool(live[c])
        lv = S[c, a:b + 1]
        f["median_spend"] = float(np.median(lv[lv > 0])) if (lv > 0).any() else 0.0
        fits[int(c)] = f
    return {"p": p, "a": a, "b": b, "s7": s7, "v7": v7, "ok": ok, "pooled_b": bp, "fits": fits, "eff": eff,
            "be": float(sim.be)}


def holdout(s7: np.ndarray, v7: np.ndarray, ok: np.ndarray, c: int) -> dict | None:
    """Walk-forward test for one campaign: fit on its usable windows that end at least HOLDOUT_GAP days before the
    first of its last HOLDOUT_TEST usable windows, predict those. The pooled b is refitted on data before the test
    too. Returns None when the campaign has under HOLDOUT_MIN usable windows."""
    days = np.where(ok[c])[0]
    if len(days) < HOLDOUT_MIN:
        return None
    test = days[-HOLDOUT_TEST:]
    t0 = int(test[0])
    train = days[days <= t0 - HOLDOUT_GAP]
    if len(train) < MIN_DAYS:
        return None
    ok_tr = ok.copy()
    ok_tr[:, t0 - HOLDOUT_GAP + 1:] = False
    f = fit_one(s7[c, train], v7[c, train], pooled_b(s7, v7, ok_tr))
    if f["a"] <= 0:
        return None
    st, vt = s7[c, test], v7[c, test]
    act = vt / st
    pred = roas_at(f["a"], f["b"], st)
    ref = train[-HOLDOUT_TEST:]
    naive = float(v7[c, ref].sum() / s7[c, ref].sum())
    hit = act > 0
    mape = float(np.mean(np.abs(pred[hit] - act[hit]) / act[hit])) if hit.any() else None
    naive_mape = float(np.mean(np.abs(naive - act[hit]) / act[hit])) if hit.any() else None
    vsum = float(vt.sum())          # error on the 30-day total, the number a budget call rests on
    tot = abs(float((pred * st).sum()) - vsum) / vsum if vsum > 0 else None
    naive_tot = abs(naive * float(st.sum()) - vsum) / vsum if vsum > 0 else None
    ds = st.mean() / s7[c, ref].mean() - 1
    act_chg = (vt.sum() / st.sum()) / naive - 1 if naive > 0 else None
    pred_chg = float(roas_at(f["a"], f["b"], st.mean()) / roas_at(f["a"], f["b"], s7[c, ref].mean()) - 1)
    direction = None
    if abs(ds) >= 0.10 and act_chg is not None:   # only judge direction when spend really moved
        direction = bool(np.sign(pred_chg) == np.sign(act_chg)) if abs(pred_chg) >= 0.02 else bool(abs(act_chg) < 0.10)
    return {"train_end": int(train[-1]), "test_start": t0, "test_end": int(test[-1]), "mape": mape,
            "naive_mape": naive_mape, "total_error": tot,
            "naive_total_error": naive_tot, "spend_change": float(ds), "roas_change_actual": act_chg,
            "roas_change_predicted": pred_chg, "direction_hit": direction, "a": f["a"], "b": f["b"],
            "source": f["source"]}


# ---------------------------------------------------------------- per campaign read

def _best_level(M: dict, c: int) -> dict | None:
    """The 28-day non-sale window with the best ROAS (live >= 21 days, enough spend that one order can't make it)."""
    p, a, b, f = M["p"], M["a"], M["b"], M["fits"][c]
    S, V = p.S[c], p.V[c]
    cs, cv = csum(S[None, :])[0], csum(V[None, :])[0]
    s28, v28 = roll(cs, 28), roll(cv, 28)
    live28 = roll(csum((S > 0).astype(float)[None, :])[0], 28)
    promo28 = roll(csum(np.asarray(p.promo, float)[None, :])[0], 28)
    t = np.arange(len(S))
    good = (t >= a + 27) & (t <= b) & (live28 >= 21) & (promo28 == 0) & (s28 >= 28 * 0.25 * max(f["median_spend"], 1))
    if not good.any():
        return None
    r = np.where(good, v28 / np.where(s28 > 0, s28, 1), -1)
    e = int(np.argmax(r))
    w = S[e - 27:e + 1]
    lvl = float(np.median(w[w > 0]))
    return {"spend": _i(lvl), "roas_expected": _r(roas_at(f["a"], f["b"], lvl)), "roas_seen": _r(r[e]),
            "window": f"{p.dates[e - 27].date()} to {p.dates[e].date()}", "_s": lvl}


def _steps(M: dict, c: int) -> list[dict]:
    """The campaign's own spend levels (10th, 50th, 90th percentile of its usable windows) and ROAS there."""
    f, ok = M["fits"][c], M["ok"][c]
    s, v = M["s7"][c, ok], M["v7"][c, ok]
    if len(s) < 7:
        return []
    out = []
    for q in (10, 50, 90):
        lvl = float(np.percentile(s, q))
        band = (s >= lvl * 0.85) & (s <= lvl * 1.15)
        out.append({"spend": _i(lvl), "roas_expected": _r(roas_at(f["a"], f["b"], lvl)),
                    "roas_seen": _r(v[band].sum() / s[band].sum()) if band.sum() >= 5 else None,
                    "days_seen": int(band.sum()), "percentile": q})
    return out


def _optimal(f: dict, be: float, base: float) -> float:
    """Spend where marginal ROAS = break-even, clipped to [0.25x, 2x] of today's spend and the historical max."""
    lo = 0.25 * base
    hi = max(min(2.0 * base, max(f["hi"], base)), lo)
    if f["a"] <= 0:
        return lo
    if f["b"] >= 1.0 - 1e-9:
        return hi if f["a"] > be else lo
    if hi <= 0 or be <= 0:
        return hi
    # s = (a * b / be) ** (1 / (1 - b)), worked in logs and clipped before exp: with b near 1 the power is huge
    # and the plain form overflows (OverflowError), which took down the whole Budget Curves screen.
    log_s = (np.log(f["a"]) + np.log(f["b"]) - np.log(be)) / (1.0 - f["b"])
    if log_s >= np.log(hi):
        return float(hi)
    if lo > 0 and log_s <= np.log(lo):
        return float(lo)
    return float(np.clip(np.exp(log_s), lo, hi))


def _verdict(f: dict, be: float, alt: float) -> tuple[str, str, float]:
    a_, b_, now = f["a"], f["b"], f["spend_now"]
    gp = lambda s: rev(a_, b_, s) / be - s
    r_now, m_now = float(roas_at(a_, b_, now)), float(marginal_at(a_, b_, now))
    opt = _optimal(f, be, now)
    if m_now > be:
        return "scale", (f"The next {_cur.unit_word()} still earns {m_now:.1f}x, over break-even {be:.2f}; "
                         f"try {rupees(opt)}/day."), opt
    if r_now >= be:
        return "hold", (f"ROAS {r_now:.1f}x clears break-even; the next {_cur.unit_word()} earns {m_now:.1f}x, so don't add. "
                        f"Profit peaks near {rupees(opt)}/day."), now
    lo = f["lo"] if f["lo"] > 0 else 0.25 * now
    r_lo = float(roas_at(a_, b_, lo))
    if r_lo < alt and gp(lo) < 0:
        return "pause", (f"Even at {rupees(lo)}/day expect {r_lo:.1f}x, under break-even and the {alt:.1f}x "
                         f"elsewhere."), 0.0
    target = float(min(max(opt, lo), now))
    gain = gp(target) - gp(now)
    if roas_at(a_, b_, target) >= be or gain >= 0.10 * abs(gp(now)):
        return "step_down", (f"{r_now:.1f}x at {rupees(now)}/day is under break-even {be:.2f}; "
                             f"at {rupees(target)}/day expect {roas_at(a_, b_, target):.1f}x."), target
    return "hold", (f"{r_now:.1f}x is under break-even {be:.2f} but beats {alt:.1f}x elsewhere; cutting barely "
                    f"helps."), now


def _alt(M: dict, c: int) -> float:
    """Where freed money would go: the best marginal ROAS among the other live campaigns, after move efficiency."""
    others = [marginal_at(f["a"], f["b"], f["spend_now"]) for k, f in M["fits"].items()
              if k != c and f["live"] and f["spend_now"] > 0 and f["a"] > 0]
    if others:
        return float(max(others)) * M["eff"]
    p, b = M["p"], M["b"]
    s = float(p.aS[max(0, b - 13):b + 1].sum())
    return (float(p.aV[max(0, b - 13):b + 1].sum()) / s if s else 0.0) * M["pooled_b"] * M["eff"]


def curves(sim, frm: str | None = None, to: str | None = None) -> dict:
    """Per campaign budget response curve and a verdict at today's budget. See the module docstring."""
    M = _model(sim, frm, to)
    p, a, b, be = M["p"], M["a"], M["b"], M["be"]
    tests = {c: holdout(M["s7"], M["v7"], M["ok"], c) for c in M["fits"]}
    rows = []
    for c, f in M["fits"].items():
        h = tests.get(c)
        base = f["spend_now"] if f["live"] and f["spend_now"] > 0 else f["median_spend"]
        pts = np.linspace(0.25, 2.5, N_POINTS) * base
        row = {"campaign_id": p.ids[c], "campaign": p.names[c], "live": f["live"], "spend_now": _i(f["spend_now"]),
               "roas_now": _r(f["roas_now"]) if f["roas_now"] is not None else None, "elasticity_b": _r(f["b"], 3),
               "fit": {"source": f["source"], "days": f["days"], "r2": f["r2"], "b_own": f["b_own"],
                       "spend_spread": f["spread"], "holdout_mape": _r(h["mape"]) if h and h["mape"] is not None else None,
                       "holdout_naive_mape": _r(h["naive_mape"]) if h and h["naive_mape"] is not None else None,
                       "holdout_direction_hit": h["direction_hit"] if h else None},
               "spend_range_seen": [_i(f["lo"]), _i(f["hi"])],
               "curve": [{"spend": _i(s), "roas": _r(roas_at(f["a"], f["b"], s)),
                          "marginal_roas": _r(marginal_at(f["a"], f["b"], s))} for s in pts] if base > 0 else []}
        bl = _best_level(M, c)
        row["best_level"] = {k: v for k, v in bl.items() if not k.startswith("_")} if bl else None
        row["steps"] = _steps(M, c)
        if f["live"] and f["spend_now"] > 0 and f["a"] > 0:
            v, why, target = _verdict(f, be, _alt(M, c))
            opt = _optimal(f, be, f["spend_now"])
            row.update(roas_expected_now=_r(roas_at(f["a"], f["b"], f["spend_now"])),
                       marginal_roas_now=_r(marginal_at(f["a"], f["b"], f["spend_now"])),
                       optimal_spend=_i(opt), roas_at_optimal=_r(roas_at(f["a"], f["b"], opt)),
                       verdict=v, target_spend=_i(target), why=why,
                       gp_per_day_now=_i(rev(f["a"], f["b"], f["spend_now"]) / be - f["spend_now"]),
                       gp_per_day_at_target=_i(rev(f["a"], f["b"], target) / be - target))
        else:
            row.update(roas_expected_now=None, marginal_roas_now=None, optimal_spend=None, roas_at_optimal=None,
                       verdict="off" if not f["live"] else "no_data", target_spend=None,
                       why="Not spending now; curve drawn at its usual daily spend." if not f["live"]
                       else "Live but no revenue on its usable days yet; too early for a curve.")
        rows.append(row)
    rows.sort(key=lambda r: (not r["live"], -(r["spend_now"] or 0), -(r["spend_range_seen"][1] or 0)))
    done = [h for h in tests.values() if h is not None]
    mapes = [h["mape"] for h in done if h["mape"] is not None]
    naive = [h["naive_mape"] for h in done if h["naive_mape"] is not None]
    dirs = [h["direction_hit"] for h in done if h["direction_hit"] is not None]
    tots = [h["total_error"] for h in done if h["total_error"] is not None]
    ntots = [h["naive_total_error"] for h in done if h["naive_total_error"] is not None]
    s14 = float(p.aS[max(0, b - 13):b + 1].sum())
    return {
        "from": str(p.dates[a].date()), "to": str(p.dates[b].date()), "breakeven_roas": be,
        "pooled_elasticity": _r(M["pooled_b"], 3),
        "curve_reliability": {"median_mape": _r(float(np.median(mapes))) if mapes else None,
                              "naive_median_mape": _r(float(np.median(naive))) if naive else None,
                              "median_30d_total_error": _r(float(np.median(tots))) if tots else None,
                              "naive_median_30d_total_error": _r(float(np.median(ntots))) if ntots else None,
                              "direction_hit_share": _r(float(np.mean(dirs))) if dirs else None,
                              "n_tested": len(done), "n_direction_tested": len(dirs),
                              "how": f"Per campaign with >= {HOLDOUT_MIN} usable days: fit on all but the last "
                                     f"{HOLDOUT_TEST} (with a {HOLDOUT_GAP}-day gap), predict their 7-day ROAS. Naive "
                                     "= ROAS stays at the last 30 training days. 30d total error = error on the "
                                     "held-out 30 days' revenue added up. Direction is judged only where "
                                     "spend moved >= 10%."},
        "campaigns": rows,
        "account": {"spend_now": _i(float(p.aS[max(0, b - 6):b + 1].mean())),
                    "roas_now": _r(float(p.aV[max(0, b - 13):b + 1].sum()) / s14) if s14 else None},
    }


# ---------------------------------------------------------------- budget planner

def plan(sim, budget_change: float = 0.0, frm: str | None = None, to: str | None = None, keep=None,
         pause=None) -> dict:
    """Move or add daily budget across today's live campaigns, the next step always to the campaign that loses the
    least ROAS as it scales (highest marginal ROAS), and taken from the one that loses the most.

    Starting from today's spend (7-day average): campaigns in `pause` go to 0 and free their money; budget_change
    (₹/day, may be negative) is added; free money goes out in steps of max(₹1,000, 2% of today's total) to the best
    step, cuts come from the worst step; then steps keep moving from the worst to the best campaign while that
    earns more revenue. Caps: 2x today's spend and 1.25x the campaign's historical max daily spend. Money beyond the
    historical max earns move_efficiency (sim.rules0) of the curve's revenue and is marked extrapolated. `keep`
    campaigns do not change."""
    M = _model(sim, frm, to)
    p, be, eff = M["p"], M["be"], M["eff"]
    keep = {str(x) for x in (keep or [])}
    pause = {str(x) for x in (pause or [])}
    cs = [c for c, f in M["fits"].items() if f["live"] and f["spend_now"] > 0]
    nocurve = {c for c in cs if M["fits"][c]["a"] <= 0}      # live, but no revenue to draw a curve from yet
    F = {c: M["fits"][c] for c in cs}
    now = {c: F[c]["spend_now"] for c in cs}
    H = {c: max(F[c]["hi"], now[c]) for c in cs}
    cap = {c: max(min(2.0 * now[c], 1.25 * H[c]), now[c]) for c in cs}

    def R(c, s):    # planned revenue: curve, with the move-efficiency haircut on spend beyond the historical max
        f = F[c]
        if s <= H[c]:
            return float(rev(f["a"], f["b"], s))
        return float(rev(f["a"], f["b"], H[c]) + eff * (rev(f["a"], f["b"], s) - rev(f["a"], f["b"], H[c])))

    plan_s = {c: (0.0 if p.ids[c] in pause else now[c]) for c in cs}
    fixed = {c for c in cs if p.ids[c] in keep or p.ids[c] in pause} | nocurve
    total_now = sum(now.values())
    target = max(total_now + float(budget_change), sum(plan_s[c] for c in fixed))
    step = max(1000.0, 0.02 * total_now)
    free = target - sum(plan_s.values())
    movable = [c for c in cs if c not in fixed]

    def best_add(amt, skip=None):
        g = [((R(c, plan_s[c] + amt) - R(c, plan_s[c])) / amt, c) for c in movable
             if c != skip and plan_s[c] + amt <= cap[c] + 1e-6]
        return max(g) if g else None

    def worst_cut(amt, skip=None):
        g = [((R(c, plan_s[c]) - R(c, plan_s[c] - amt)) / amt, c) for c in movable
             if c != skip and plan_s[c] - amt >= -1e-6]
        return min(g) if g else None

    for _ in range(100000):
        if abs(free) < 1.0:
            break
        amt = min(step, abs(free))
        if free > 0:
            pick = best_add(amt)
            if pick is None:                   # every campaign is at its cap: say so, don't force it
                break
            plan_s[pick[1]] += amt
            free -= amt
        else:
            pick = worst_cut(amt)
            if pick is None:                   # no campaign has a full step left: take what the biggest has
                c = max(movable, key=lambda k: plan_s[k], default=None)
                if c is None or plan_s[c] <= 0:
                    break
                amt = min(amt, plan_s[c])
                pick = (0.0, c)
            plan_s[pick[1]] -= amt
            free += amt
    for _ in range(100000):                    # rebalance: move a step while it earns more revenue
        out = worst_cut(step)
        if out is None:
            break
        inn = best_add(step, skip=out[1])
        if inn is None or inn[0] <= out[0] * 1.01:
            break
        plan_s[out[1]] -= step
        plan_s[inn[1]] += step

    rows = []
    for c in cs:
        f, s0, s1 = F[c], now[c], plan_s[c]
        r0, r1 = R(c, s0), R(c, s1)
        rows.append({"campaign_id": p.ids[c], "campaign": p.names[c], "spend_now": _i(s0), "spend_after": _i(s1),
                     "delta": _i(s1 - s0), "roas_now_expected": _r(r0 / s0) if s0 else None,
                     "roas_after_expected": _r(r1 / s1) if s1 > 0 else None,
                     "marginal_roas_after": _r(marginal_at(f["a"], f["b"], s1) * (eff if s1 > H[c] else 1.0))
                     if s1 > 0 else None,
                     "revenue_now": _i(r0), "revenue_after": _i(r1), "extrapolated": bool(s1 > H[c] + 1e-6),
                     "historical_max_spend": _i(H[c]), "cap": _i(cap[c]), "elasticity_b": _r(f["b"], 3),
                     "fit_source": f["source"], "kept": p.ids[c] in keep, "paused": p.ids[c] in pause,
                     "held_no_curve": c in nocurve})
    rows.sort(key=lambda r: -abs(r["delta"]))
    S0, S1 = sum(now.values()), sum(plan_s.values())
    V0, V1 = sum(R(c, now[c]) for c in cs), sum(R(c, plan_s[c]) for c in cs)
    moves = []
    for r in rows[:3]:
        if abs(r["delta"]) < 1:
            continue
        verb = "Add" if r["delta"] > 0 else "Cut"
        tail = (f"ROAS {r['roas_now_expected']}x to {r['roas_after_expected']}x" if r["roas_after_expected"] is not None
                else "paused")
        moves.append(f"{verb} {rupees(abs(r['delta']))}/day {'to' if r['delta'] > 0 else 'from'} {r['campaign']} "
                     f"({rupees(r['spend_now'])} to {rupees(r['spend_after'])}/day): expected {tail}"
                     + (" (beyond its history, a guess)" if r["extrapolated"] else "") + ".")
    left = target - S1
    if left >= 1:
        moves.append(f"{rupees(left)}/day not placed: every campaign is at its cap (2x today or 1.25x its record).")
    elif left <= -1:
        moves.append(f"{rupees(-left)}/day could not be cut: the campaigns that may change have nothing left.")
    if nocurve:
        moves.append("Not moved (no revenue yet to draw a curve): " + ", ".join(p.names[c] for c in nocurve) + ".")
    pvs = []
    for c in cs:
        if p.ids[c] not in pause:
            continue
        bl = _best_level(M, c)
        f = F[c]
        lvl = bl["_s"] if bl else (f["lo"] or now[c])
        gp_step = float(rev(f["a"], f["b"], lvl) / be - lvl)
        pvs.append({"campaign_id": p.ids[c], "campaign": p.names[c], "gp_per_day_if_paused": 0,
                    "gp_per_day_now": _i(rev(f["a"], f["b"], now[c]) / be - now[c]),
                    "step_down_spend": _i(lvl), "roas_at_step_down": _r(roas_at(f["a"], f["b"], lvl)),
                    "gp_per_day_if_stepped_down": _i(gp_step),
                    "better": "step_down" if gp_step > 0 else "pause"})
    return {
        "from": str(p.dates[M["a"]].date()), "to": str(p.dates[M["b"]].date()), "breakeven_roas": be,
        "budget_change": _i(budget_change), "step": _i(step), "move_efficiency": eff, "campaigns": rows,
        "totals": {"spend_now": _i(S0), "spend_after": _i(S1), "unallocated": _i(left),
                   "revenue_now": _i(V0), "revenue_after": _i(V1), "roas_now": _r(V0 / S0) if S0 else None,
                   "roas_after": _r(V1 / S1) if S1 else None,
                   "gross_profit_change": _i((V1 - V0) / be - (S1 - S0))},
        "summary": moves, "pause_vs_step_down": pvs,
        "note": "Revenue is the curve's expected daily revenue at each spend, not last week's actual; spend past a "
                "campaign's own history is extrapolated and haircut by move efficiency.",
    }
