"""Budget response curves (core/sim/curves.py) on synthetic campaigns whose true curve is known. No warehouse."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from core.sim import curves as C
from core.sim.engine import Panel

BE = 3.0
T = 400
DATES = pd.date_range("2025-01-01", periods=T)


class FakeSim:
    def __init__(self, panel):
        self.panel, self.be = panel, BE
        self.rules0 = {"money": {"move_efficiency": 0.8}}


def wave(mid, swing, period=90, phase=0.0):
    t = np.arange(T)
    return mid * np.exp(swing * np.sin(2 * np.pi * t / period + phase))


def panel(camps: dict, promo=None) -> Panel:
    """camps: id -> (spend per day, a, b). Revenue = a * spend^b times a little seeded noise."""
    rng = np.random.default_rng(0)
    ids = list(camps)
    S = np.array([camps[k][0] for k in ids], float)
    V = np.array([camps[k][1] * np.power(camps[k][0], camps[k][2]) for k in ids], float)
    V *= np.exp(rng.normal(0, 0.05, V.shape))
    pr = np.zeros(T, bool) if promo is None else promo
    V[:, pr] *= 3.0                                    # sale days sell far more: the fit must ignore them
    return Panel(DATES, ids, [f"Campaign {k}" for k in ids], S, V, np.ones_like(S), S.sum(0), V.sum(0),
                 np.ones(T), pr.copy(), pr.copy(), BE, pd.DataFrame())


def row(out, cid):
    return next(r for r in out["campaigns"] if r["campaign_id"] == cid)


def test_constant_roas_campaign_scales():
    p = panel({"A": (wave(3000, 0.5), 4.0, 1.0), "B": (wave(2000, 0.5, phase=1.0), 4.0, 1.0)})
    out = C.curves(FakeSim(p))
    a = row(out, "A")
    assert a["fit"]["source"] == "own"
    assert a["elasticity_b"] == pytest.approx(1.0, abs=0.05)
    assert a["roas_expected_now"] == pytest.approx(4.0, rel=0.1)
    assert a["verdict"] == "scale"
    assert all(len(r["why"].split()) <= 20 for r in out["campaigns"])
    json.dumps(out, ensure_ascii=False)                # JSON-able


def test_diminishing_returns_and_optimal_spend():
    true_a, true_b = 379.5, 0.5                        # marginal ROAS = break-even (3.0) at (a*b/be)^2 = ₹4,000/day
    promo = np.zeros(T, bool)
    promo[200:210] = True
    p = panel({"A": (wave(5000, 0.6), true_a, true_b), "B": (wave(3000, 0.6, phase=2.0), 200.0, true_b)}, promo)
    out = C.curves(FakeSim(p))
    a = row(out, "A")
    assert a["fit"]["source"] == "own"
    assert a["elasticity_b"] == pytest.approx(0.5, abs=0.05)
    roas = [pt["roas"] for pt in a["curve"]]
    assert len(roas) == 24 and all(x > y for x, y in zip(roas, roas[1:]))      # ROAS falls as spend rises
    s_star = (true_a * true_b / BE) ** 2
    assert a["optimal_spend"] == pytest.approx(s_star, rel=0.10)
    assert a["best_level"] is not None and a["steps"]


def test_planner_moves_money_to_the_lowest_roas_loss():
    p = panel({"HI": (wave(5000, 0.6), 400.0, 0.5), "LO": (wave(5000, 0.6, phase=0.5), 150.0, 0.5)})
    sim = FakeSim(p)
    for change in (0, 3000, -2000):
        r = C.plan(sim, change)
        by = {x["campaign_id"]: x for x in r["campaigns"]}
        assert r["totals"]["spend_after"] == pytest.approx(r["totals"]["spend_now"] + change, abs=2)
        assert by["HI"]["delta"] > 0 and by["LO"]["delta"] < 0
        assert r["totals"]["revenue_after"] > r["totals"]["revenue_now"] - 1 or change < 0
        assert r["summary"]
    r = C.plan(sim, 0, keep=["LO"])
    assert {x["campaign_id"]: x["delta"] for x in r["campaigns"]} == {"HI": 0, "LO": 0}
    r = C.plan(sim, 0, pause=["LO"])
    by = {x["campaign_id"]: x for x in r["campaigns"]}
    assert by["LO"]["spend_after"] == 0 and by["HI"]["delta"] > 0
    assert r["pause_vs_step_down"][0]["campaign_id"] == "LO"
    assert r["pause_vs_step_down"][0]["gp_per_day_if_paused"] == 0


def test_holdout_fits_only_on_the_past():
    p = panel({"A": (wave(5000, 0.6), 379.5, 0.5), "B": (wave(3000, 0.6, phase=2.0), 200.0, 0.5)})
    s7, v7, ok = C._series(p, 0, T - 1)
    h1 = C.holdout(s7, v7, ok, 0)
    assert h1["train_end"] <= h1["test_start"] - C.HOLDOUT_GAP      # the fit window ends before the test window
    assert h1["test_end"] == T - 1
    p.V[:, h1["train_end"] + 1:] *= 10                               # the future changes completely
    s7b, v7b, okb = C._series(p, 0, T - 1)
    h2 = C.holdout(s7b, v7b, okb, 0)
    assert (h2["a"], h2["b"]) == (h1["a"], h1["b"])                  # ... and the fit does not move
    assert h2["mape"] != h1["mape"]
    out = C.curves(FakeSim(p))
    assert out["curve_reliability"]["n_tested"] == 2


def test_no_spend_spread_falls_back_to_pooled():
    p = panel({"A": (wave(5000, 0.6), 379.5, 0.5), "B": (wave(3000, 0.6, phase=2.0), 200.0, 0.5),
               "FLAT": (np.full(T, 3000.0), 400.0, 0.5)})
    out = C.curves(FakeSim(p))
    f = row(out, "FLAT")
    assert f["fit"]["source"] == "pooled"
    assert f["elasticity_b"] == out["pooled_elasticity"]
    assert out["pooled_elasticity"] == pytest.approx(0.5, abs=0.05)
    assert f["roas_expected_now"] == pytest.approx(400 / np.sqrt(3000), rel=0.1)    # level still its own


def test_optimal_spend_does_not_overflow_when_b_is_near_one():
    # b just under 1 makes the power 1 / (1 - b) huge; the plain closed form raised OverflowError and broke the screen.
    f = {"a": 3.6, "b": 0.9995, "hi": 9000.0}
    assert C._optimal(f, 1.79, 3000.0) == 6000.0                  # profitable: capped at 2x today's spend
    assert C._optimal({**f, "a": 1.2}, 1.79, 3000.0) == 750.0    # under break-even: floored at 0.25x


@pytest.mark.parametrize("a,b", [(379.5, 0.5), (40.0, 0.7), (8.0, 0.85), (2.0, 0.3)])
def test_optimal_spend_matches_the_closed_form(a, b):
    f, be, base = {"a": a, "b": b, "hi": 20000.0}, BE, 4000.0
    want = float(np.clip((a * b / be) ** (1 / (1 - b)), 0.25 * base, min(2 * base, 20000.0)))
    assert C._optimal(f, be, base) == pytest.approx(want, rel=1e-9)
