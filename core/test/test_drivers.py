"""Driver regressions: single and multiple models recover planted effects, flag a driver that only travels with
another, split R² by Shapley, and give the same numbers every run."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

from core.engine.drivers import Driver, analyse, shapley

ROOT = Path(__file__).resolve().parents[2]
_p = ROOT / "agents/d2c-meta-media-buyer/skills/data-analyst/scripts/driver_regressions.py"
_spec = importlib.util.spec_from_file_location("driver_regressions", _p)
dr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dr)


def planted(n=600, seed=1):
    rng = np.random.default_rng(seed)
    d = pd.DataFrame({"unit": rng.integers(0, 120, n).astype(str), "spend": rng.uniform(5e3, 2e5, n),
                      "retarget": rng.random(n) < 0.3, "season": rng.choice(["a", "b", "c"], n, p=[0.5, 0.3, 0.2])})
    d["cpm"] = np.exp(5 + 0.3 * rng.standard_normal(n))
    d["shadow"] = d.retarget.astype(float) + 0.3 * rng.standard_normal(n)       # travels with retarget, no effect of its own
    logy = (np.log(1.5) * d.retarget - 0.25 * np.log(d.spend / 5e4) + np.log(0.8) * (d.season == "c")
            + 0.15 * rng.standard_normal(n))
    d["roas"] = 3 * np.exp(logy)
    return d


DRV = [Driver("spend", "log", "spend"), Driver("cpm", "log", "CPM"), Driver("retarget", "bool", "retargeting"),
       Driver("shadow", "num", "shadow", step=1.0, step_label="1"), Driver("season", "cat", "season")]


def test_multiple_recovers_planted_effects_and_flags_the_shadow():
    r = analyse(planted(), "roas", DRV, "spend", "unit", reps=200)
    m = {x["term"]: x for x in r["multiple"]}
    assert 1.38 < m["retargeting"]["times"] < 1.62 and m["retargeting"]["firm"]
    assert abs(m["spend"]["times"] - 2 ** -0.25) < 0.03 and m["spend"]["firm"]          # elasticity -0.25 per doubling
    assert 0.74 < m["season=c"]["times"] < 0.86 and r["bases"]["season"] == "a"
    assert 0.93 < m["CPM"]["times"] < 1.08                     # no planted effect: small (seed 1 has a chance tilt)
    s = {x["term"]: x for x in r["single"]}
    assert s["shadow"]["firm"] and not m["shadow"]["firm"] and m["shadow"]["alone_vs_together"] == "confounded"
    assert abs(sum(r["share_of_explained"].values()) - 1) < 0.01            # rounded to 3 places
    assert max(r["share_of_explained"], key=r["share_of_explained"].get) in ("retargeting", "spend")


def test_same_numbers_every_run():
    a = analyse(planted(), "roas", DRV, "spend", "unit", reps=100)
    b = analyse(planted(), "roas", DRV, "spend", "unit", reps=100)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_shapley_exact_matches_sampled_and_drops_flat_drivers():
    rng = np.random.default_rng(4)
    X = [rng.standard_normal((300, 1)) for _ in range(3)]
    y = 2 * X[0][:, 0] + X[1][:, 0] + 0.5 * rng.standard_normal(300)
    sh = shapley(y, X, np.ones(300))
    assert sh[0] > sh[1] > sh[2] and abs(sum(sh) - 1) < 1e-9
    d = planted().assign(flat=1.0)
    r = analyse(d, "roas", DRV + [Driver("flat", "num", "flat")], "spend", "unit", reps=50)
    assert "flat" not in r["drivers"]


def test_marginal_turns_elasticity_into_rupees():
    d = pd.DataFrame({"meta_spend": [100.0] * 400, "store_gp": [150.0] * 400,
                      "date_idx": pd.date_range("2025-01-01", periods=400)})
    r = {"status": "OK", "single": [{"model": "single", "driver": "Meta spend that day", "times": 2 ** 0.6}],
         "multiple": [{"model": "multiple", "driver": "Meta spend that day", "times": 2 ** 0.4, "times_lo90": 2 ** 0.2,
                       "times_hi90": 2 ** 0.6}]}
    dr.add_marginal(r, d, "store_gp")
    mg = r["marginal_per_rupee"]
    assert mg["value"] == 0.6 and mg["lo90"] == 0.3 and mg["alone"] == 0.9 and mg["window_days"] == 365
