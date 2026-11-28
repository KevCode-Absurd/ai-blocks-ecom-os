"""Incrementality (core/engine/incrementality.py) on synthetic brands with a known true lift: the natural experiments
and the regression recover it, the geo read-out recovers a planted holdout effect, the power calcs behave, tests and
the factor save to inputs/lift_tests.yaml (with a .bak), and blindspots says what was measured. No network."""

from __future__ import annotations

import json
import math
import sys

import numpy as np
import pandas as pd
import pytest
import yaml

from core.engine import incrementality as I
from core.engine.workspace import REPO

sys.path.insert(0, str(REPO / "agents" / "d2c-meta-media-buyer" / "skills" / "account-auditor" / "scripts"))
import blindspots as B  # noqa: E402

AOV = 10_000.0
BETA = 10.0          # true: 10 extra orders a day per 1 lakh of daily spend
LAM = 0.3            # true carry-over
TRUE_IROAS = BETA * AOV / 1e5   # = 1.0
META_ROAS = 2.5


def synth(seed=1, days=720, organic=8.0, beta=BETA, n_dips=28, spend=40_000.0):
    """Daily store and Meta data with a known incremental effect, weekday and sale-day swings, and spend dips."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", periods=days, freq="D")
    wk = np.array([1.0, 0.95, 1.0, 1.0, 1.1, 1.25, 1.2])[idx.day_of_week]
    sale = np.zeros(days, bool)
    events = []
    for s in (int(days * 0.14), int(days * 0.46), int(days * 0.78)):
        sale[s:s + 6] = True
        events.append({"event_name": f"sale {s}", "start_date": str(idx[s].date()), "end_date": str(idx[s + 5].date()),
                       "event_type": "sale", "is_sale": True, "status": "confirmed"})
    sp = spend * np.exp(rng.normal(0, 0.08, days)) * np.where(sale, 1.5, 1.0)
    taken = sale.copy()
    for s in range(len(taken)):   # keep dips away from sales and the days after
        if sale[s]:
            taken[max(0, s - 3):s + 12] = True
    for s in np.linspace(40, days - 15, n_dips).astype(int):   # evenly spread, skipping any that land near a sale
        s = int(s + rng.integers(0, 5))
        ln = int(rng.integers(1, 6))
        if taken[s - 6:s + ln + 6].any():
            continue
        sp[s:s + ln] *= 0.0 if rng.random() < 0.4 else 0.3
        taken[s:s + ln + 3] = True
    org = organic * wk * np.where(sale, 1.8, 1.0)
    inc = beta * I.adstock(sp / 1e5, LAM)
    orders = rng.poisson(org + inc)
    revenue = np.array([rng.gamma(4.0, AOV / 4.0, k).sum() if k else 0.0 for k in orders])
    meta_value = sp * META_ROAS * np.exp(rng.normal(0, 0.2, days))
    store = pd.DataFrame({"date": idx, "orders": orders, "revenue": revenue, "gp": revenue * 0.3})
    meta = pd.DataFrame({"date": idx, "spend": sp, "meta_value": meta_value, "meta_purchases": meta_value / AOV})
    return store, meta, pd.DataFrame(events), {"baseline_share": org.sum() / (org + inc).sum()}


@pytest.fixture(scope="module")
def world():
    store, meta, cal, truth = synth()
    return I.frame(store, meta, cal), truth


def test_natural_experiments_recover_the_true_iroas(world):
    d, _ = world
    ne = I.natural_experiments(d, AOV)
    assert ne["n"] >= 20
    assert ne["iroas"] == pytest.approx(TRUE_IROAS, abs=0.3)          # within 30%
    assert ne["low"] < TRUE_IROAS < ne["high"]                         # the range covers the truth
    assert ne["meta_roas_normal"] == pytest.approx(META_ROAS, rel=0.1)
    assert ne["factor"] == pytest.approx(TRUE_IROAS / META_ROAS, abs=0.15)
    assert ne["confidence"] in ("low", "medium")                       # history is never "high"
    assert all(p["spend_not_spent"] > 0 for p in ne["periods"])


def test_regression_recovers_the_effect_and_the_baseline(world):
    d, truth = world
    r = I.regression(d, AOV, reps=150)
    assert r["orders_per_lakh"] == pytest.approx(BETA, rel=0.25)
    assert r["iroas"] == pytest.approx(TRUE_IROAS, rel=0.25)
    assert r["orders_per_lakh_low"] < BETA < r["orders_per_lakh_high"]
    assert r["baseline_share"] == pytest.approx(truth["baseline_share"], abs=0.08)
    assert r["baseline_share_low"] < truth["baseline_share"] < r["baseline_share_high"]
    assert r["adstock"] in I.ADSTOCK and r["confidence"] == "low"


def test_no_ads_effect_reads_as_near_zero():
    est, covered = [], 0
    for seed in range(4, 10):
        store, meta, cal, _ = synth(seed=seed, beta=0.0)
        d = I.frame(store, meta, cal)
        ne = I.natural_experiments(d, AOV, reps=200)
        est.append(ne["iroas"])
        covered += ne["low"] < 0 < ne["high"]
    assert abs(np.mean(est)) < 0.2 and covered >= 4                    # centred on zero; the range mostly covers it
    assert I.regression(d, AOV, reps=60)["baseline_share"] > 0.9


def test_dips_skip_sale_days_and_the_days_after(world):
    d, _ = world
    for a, b in I.find_dips(d):
        span = d.loc[a:b]
        assert not span.sale.any() and not span.post_sale.any()


# ------------------------------------------------------------------ geo
def geo_world(seed=2, n_reg=10, days=150, test_from=100, effect=0.3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-01-01", periods=days, freq="D")
    size = rng.uniform(2, 12, n_reg)
    common = np.exp(rng.normal(0, 0.15, days)) * np.array([1, 1, 1, 1, 1.1, 1.3, 1.2])[idx.day_of_week]
    test = list(range(0, n_reg, 3))
    lam = size[None, :] * common[:, None]
    lost = np.zeros_like(lam)
    lost[test_from:, test] = effect * lam[test_from:, test]   # Meta off: the test regions lose 30% of orders
    y = rng.poisson(lam - lost)
    pv = pd.DataFrame(y, index=idx, columns=[f"R{i}" for i in range(n_reg)])
    return pv, [f"R{i}" for i in test], float(lost.sum()), idx[test_from]


def test_geo_did_readout_recovers_the_planted_holdout():
    pv, test, truth, t0 = geo_world()
    ctrl = [c for c in pv.columns if c not in test]
    end = pv.index[-1]
    r = I.did_readout(pv[test].sum(1), pv[ctrl].sum(1), (str((t0 - pd.Timedelta(days=60)).date()), str((t0 - pd.Timedelta(days=1)).date())),
                      (str(t0.date()), str(end.date())), spend_saved=100_000.0, rev_t=pv[test].sum(1) * AOV, rev_c=pv[ctrl].sum(1) * AOV)
    assert r["ok"] and r["orders_lost"] == pytest.approx(truth, rel=0.25)
    assert r["orders_lost_low"] < truth < r["orders_lost_high"]
    assert r["iroas"] == pytest.approx(truth * AOV / 100_000.0, rel=0.25)
    assert r["confidence"] in ("high", "medium")


def test_match_regions_splits_by_share_and_tracks():
    pv, *_ = geo_world(effect=0.0)
    m = I.match_regions(pv, share=0.3, tries=800)
    assert m["ok"] and set(m["test"]).isdisjoint(m["control"]) and set(m["test"]) | set(m["control"]) == set(pv.columns)
    assert m["test_share"] == pytest.approx(0.3, abs=0.1) and m["weekly_corr"] > 0.5


# ------------------------------------------------------------------ power
def test_power_calcs_behave():
    assert I.geo_power(100, 0.5, 28, 56, overdispersion=1.0) == pytest.approx(2.8 * math.sqrt(100 * 28 * 1.5), rel=1e-3)
    per_day = [I.geo_power(10, 0.2, dd, 2 * dd) / dd for dd in (14, 28, 56)]
    assert per_day[0] > per_day[1] > per_day[2]                       # longer tests detect smaller daily effects
    pct = [I.geo_power(10, sh, 28, 56) / (sh * 10 * 28) for sh in (0.1, 0.2, 0.4)]
    assert pct[0] > pct[1] > pct[2]                                   # bigger holdouts detect smaller shares
    assert I.time_split_power(3, 28) > I.time_split_power(3, 56) > I.time_split_power(3, 112)
    assert I.lift_power(5, 0.1, 28) > I.lift_power(5, 0.2, 28) > I.lift_power(5, 0.2, 56)
    assert I.time_split_power(3, 2) == float("inf")


def test_geo_power_matches_simulated_noise():
    """With no effect, the spread of the DiD estimate over many simulated tests is what geo_power assumes (MDE / 2.8)."""
    rng = np.random.default_rng(8)
    mu, share, days, pre = 20.0, 0.3, 28, 56
    est = []
    for _ in range(400):
        t = rng.poisson(share * mu, pre + days).astype(float)
        c = rng.poisson((1 - share) * mu, pre + days).astype(float)
        k = t[:pre].sum() / c[:pre].sum()
        est.append((k * c[pre:] - t[pre:]).sum())
    sd = float(np.std(est))
    assert I.geo_power(mu, share, days, pre, overdispersion=1.0) / I.Z_MDE == pytest.approx(sd, rel=0.2)


def test_design_gives_three_proposals_and_no_meta_writes(world):
    d, _ = world
    reg = I.regression(d, AOV, reps=50)
    dz = I.design(d, reg, 1.0)
    assert {t["action"] for t in dz["tickets"]} == {"geo_holdout_test", "conversion_lift_test", "time_split_test"}
    assert all(t["type"] == "PROPOSAL" and t["needs"] == "owner_yes" and t["meta_writes"].startswith("none") for t in dz["tickets"])
    assert dz["geo"]["needs_data"] and not dz["geo"]["ready"]          # no root: no order places
    assert dz["geo"]["options"] and dz["time_split"]["schedule"]["off_days"]
    o = dz["geo"]["recommended"]
    assert o["net_profit_effect"] == pytest.approx(o["spend_saved"] - o["gross_profit_lost"], abs=1)


# ------------------------------------------------------------------ the brand folder: lift(), tests, factor, blindspots
@pytest.fixture()
def brand(tmp_path):
    store, meta, cal, _ = synth(seed=3, days=400, organic=30.0, beta=40.0)
    # an on/off time split over the last 84 days: 3-day blocks, Meta at zero on the off blocks
    t0 = len(meta) - 84
    off = []
    for b in range(28):
        if b % 2:
            for j in range(3):
                i = t0 + b * 3 + j
                meta.loc[i, "spend"] = 0.0
                meta.loc[i, "meta_value"] = 0.0
                off.append(str(meta.date[i].date()))
    # re-draw orders so the planted effect follows the edited spend
    rng = np.random.default_rng(5)
    wk = np.array([1.0, 0.95, 1.0, 1.0, 1.1, 1.25, 1.2])[pd.DatetimeIndex(store.date).day_of_week]
    store["orders"] = rng.poisson(30 * wk + 40 * I.adstock(meta.spend.to_numpy() / 1e5, LAM))
    store["revenue"] = store.orders * AOV
    root = tmp_path / "brand-x"
    (root / "inputs").mkdir(parents=True)
    (root / "meta").mkdir()
    pd.DataFrame({"date": store.date.dt.date, "sales": store.revenue, "orders": store.orders}).to_csv(root / "inputs" / "store_daily.csv", index=False)
    pd.DataFrame({"date": meta.date.dt.date, "spend": meta.spend, "purchase_value": meta.meta_value, "purchases": meta.meta_purchases}).to_csv(
        root / "meta" / "insights_account_daily.csv", index=False)
    cal.to_csv(root / "inputs" / "sales_calendar.csv", index=False)
    return root, str(meta.date[t0].date()), str(meta.date.iloc[-1].date()), off


def test_lift_screen_end_to_end_with_a_time_split(brand):
    root, a, b, off = brand
    r = I.lift(root)
    assert r["ready"] and r["estimate"]["method"] in ("natural", "regression")
    assert r["factor"] == {"value": 1.0, "confirmed": False} and r["roas_view"]["true_roas_30d"] == r["roas_view"]["meta_roas_30d"]
    saved = I.record_test(root, {"kind": "time_split", "start": a, "end": b, "off_days": ", ".join(off), "note": "test"}, "owner@x")
    assert saved["test"]["id"].startswith("lt-") and (root / "inputs" / I.TESTS).exists()
    r = I.lift(root)
    t = r["tests"][0]
    assert t["state"] == "finished" and t["readout"]["ok"]
    assert t["readout"]["iroas"] == pytest.approx(40 * AOV / 1e5, rel=0.35)   # true iROAS 4.0
    assert r["estimate"]["method"] == "test"
    out = json.loads((root / I.OUT).read_text(encoding="utf-8"))
    assert out["tests"][0]["readout"]["iroas"] == t["readout"]["iroas"]
    # blindspots now says what was measured
    c = B.incrementality(None, 1e6, root)
    assert c["status"] == "ok" and "measured an incremental ROAS" in c["finding"] and "factor is still off" in c["finding"]


def test_record_test_validates_and_keeps_a_backup(brand):
    root, a, b, _ = brand
    with pytest.raises(ValueError):
        I.record_test(root, {"kind": "geo_holdout", "start": a, "end": b})            # no test regions
    with pytest.raises(ValueError):
        I.record_test(root, {"kind": "nope", "start": a, "end": b})
    with pytest.raises(ValueError):
        I.record_test(root, {"kind": "time_split", "start": b, "end": a})
    g = I.record_test(root, {"kind": "geo_holdout", "start": a, "end": b, "test_regions": "Kerala, Goa"})
    assert g["test"]["test_regions"] == ["Kerala", "Goa"] and g["backup"] is None
    c = I.record_test(root, {"id": g["test"]["id"], "status": "cancelled"})
    assert c["backup"] and (root / "inputs" / (I.TESTS + ".bak")).exists()
    doc = yaml.safe_load((root / "inputs" / I.TESTS).read_text(encoding="utf-8"))
    assert len(doc["tests"]) == 1 and doc["tests"][0]["status"] == "cancelled"
    geo = [t for t in I.lift(root)["tests"] if t["kind"] == "geo_holdout"][0]
    assert geo["state"] == "cancelled"


def test_factor_is_off_until_the_owner_confirms(brand):
    root, *_ = brand
    assert I.factor(root)["value"] == 1.0 and I.true_roas(3.0, root) == 3.0
    with pytest.raises(ValueError):
        I.set_factor(root, {"value": 0.6})                    # no reason given
    with pytest.raises(ValueError):
        I.set_factor(root, {"value": 9, "why": "x"})          # out of range
    I.set_factor(root, {"value": 0.6, "why": "geo test Dec", "source": "geo"}, "owner@x")
    assert I.factor(root)["confirmed"] and I.true_roas(3.0, root) == pytest.approx(1.8)
    r = I.lift(root)
    assert r["roas_view"]["true_roas_30d"] == pytest.approx(r["roas_view"]["meta_roas_30d"] * 0.6, abs=0.02)
    I.set_factor(root, {"off": True})
    assert I.factor(root) == {"value": 1.0, "confirmed": False}


def test_blindspots_history_only_still_flags_but_says_the_estimate(tmp_path):
    root = tmp_path / "b"
    (root / "outputs").mkdir(parents=True)
    (root / I.OUT).write_text(json.dumps({"natural": {"n": 6, "iroas": 1.2, "low": 0.4, "high": 2.0, "meta_roas_normal": 3.0},
                                          "regression": {"baseline_share": 0.45, "baseline_share_low": 0.3, "baseline_share_high": 0.6},
                                          "factor": {"value": 1.0, "confirmed": False}, "tests": []}), encoding="utf-8")
    c = B.incrementality(None, 5e6, root)
    assert c["status"] == "flag" and "Estimated from history, not measured" in c["finding"] and "1.2 (0.4 to 2.0)" in c["finding"]
    assert B.incrementality(None, 5e6)["status"] == "flag"     # the old call still works


def test_routes_are_listed_for_the_role_check():
    from core.console import access
    assert access.POST_ROLES["lift/factor"][0] == "owner"
    assert access.POST_ROLES["lift/test"][0] == "editor" and access.POST_ROLES["lift/design"][0] == "viewer"
