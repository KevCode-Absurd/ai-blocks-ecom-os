"""Oracle forecast engine (docs/prds/19-PRD-ORACLE.md): as-of rules, shrinkage, budget curve, backtest, ranges,
ledger and routes, on a synthetic brand whose true numbers we know."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from core.oracle import backtest as B
from core.oracle import budget, live, model as M, store
from core.oracle.model import LevelParams, Params
from core.oracle.panel import load, load_panel

START = date(2025, 1, 1)
DAYS = 420
AOV = 2000.0


def _warehouse(root: Path, *, seed: int = 3, b_true: float = 0.6, days: int = DAYS) -> Path:
    """3 campaigns (2 prospecting, 1 retargeting) x 2 ad sets x 3 ads. Each ad has a true ROAS; revenue arrives as
    whole orders. Campaign 0 changes its budget every 4 weeks; ROAS follows (spend / base)^(b_true - 1)."""
    rng = np.random.default_rng(seed)
    rows, aud, crea, elem, bev = [], [], [], [], []
    camps = [("c0", "TOF - Broad", "TOF", "broad", 3.0), ("c1", "TOF - Lookalike", "TOF", "lookalike", 2.2),
             ("c2", "RT - Visitors", "MOF+BOF", "retargeting", 5.0)]
    for cid, cname, stage, atype, c_roas in camps:
        budget_mult = 1.0
        for si in range(2):
            sid = f"{cid}s{si}"
            aud.append((sid, cid, cname, f"{cname} set {si}", stage, atype, "25-54", "all", "auto"))
            for ai in range(3):
                aid = f"{sid}a{ai}"
                crea.append((aid, sid, cid, f"ad {aid}", cname, ["video", "single_image", "carousel"][ai], "copy", "head", "SHOP", ""))
                elem.append((aid, sid, cid, "video", "", "SHOP", "", ["question", "demo", "offer"][ai]))
        for d in range(days):
            day = START + timedelta(days=d)
            if cid == "c0" and d > 0 and d % 28 == 0:
                old = 10000.0 * budget_mult
                budget_mult = float(rng.choice([0.6, 0.8, 1.25, 1.6]))
                bev.append((day, "campaign", cid, old, 10000.0 * budget_mult))
            for si in range(2):
                for ai in range(3):
                    aid = f"{cid}s{si}a{ai}"
                    true = c_roas * (1.0 + 0.15 * (ai - 1)) * (budget_mult ** (b_true - 1.0))
                    sp = 10000.0 * budget_mult / 6.0 * float(rng.uniform(0.8, 1.2))
                    k = int(rng.poisson(sp * true / AOV))
                    rv = float(rng.lognormal(np.log(AOV) - 0.125, 0.5, k).sum()) if k else 0.0
                    imp = sp * 4.0
                    clk = imp * 0.012
                    rows.append(("ad", aid, aid, cid, f"{cid}s{si}", aid, day, sp, k, rv, False, imp, clk, clk * 0.8,
                                 k * 4.0, k * 2.0, imp * 0.3, 1.2))
    df = pd.DataFrame(rows, columns=["level", "entity_id", "entity_name", "campaign_id", "adset_id", "ad_id", "date",
                                     "spend", "purchases", "purchase_value", "is_promo_day", "impressions",
                                     "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout",
                                     "video_3s_plays", "frequency"])
    sums = {c: (c, "sum") for c in ("spend", "purchases", "purchase_value", "impressions", "link_clicks",
                                     "landing_page_views", "add_to_cart", "initiate_checkout", "video_3s_plays")}
    for lvl, key in (("adset", "adset_id"), ("campaign", "campaign_id")):
        g = df.groupby([key, "date"], as_index=False).agg(**sums, campaign_id=("campaign_id", "first"),
                                                         frequency=("frequency", "mean"))
        g["level"], g["entity_id"], g["entity_name"] = lvl, g[key], g[key]
        g["adset_id"] = g[key] if lvl == "adset" else None
        g["ad_id"], g["is_promo_day"] = None, False
        df = pd.concat([df, g[df.columns]], ignore_index=True)
    acct = df[df["level"] == "campaign"].groupby("date", as_index=False).agg(**sums, frequency=("frequency", "mean"))
    acct["level"], acct["entity_id"], acct["entity_name"], acct["campaign_id"] = "account", "act", "act", None
    acct["adset_id"], acct["ad_id"], acct["is_promo_day"] = None, None, False
    df = pd.concat([df, acct[df.columns]], ignore_index=True)
    orders = pd.DataFrame({"order_id": [f"o{i}" for i in range(days)], "order_date": [START + timedelta(days=i) for i in range(days)],
                           "net_revenue": 10000.0, "gross_profit": 2500.0, "returned": False})
    db = root / "warehouse.duckdb"
    con = duckdb.connect(str(db))
    con.register("df", df)
    con.execute("create table main.meta_daily_insights as select * from df")
    con.register("aud", pd.DataFrame(aud, columns=["adset_id", "campaign_id", "campaign_name", "adset_name", "funnel_stage",
                                                   "audience_type", "age_range", "gender_target", "placements"]))
    con.execute("create table main.adset_audiences as select * from aud")
    con.register("crea", pd.DataFrame(crea, columns=["ad_id", "adset_id", "campaign_id", "ad_name", "campaign_name", "format",
                                                     "primary_text", "headline", "cta", "video_lengths_s"]))
    con.execute("create table main.meta_creatives as select * from crea")
    con.register("elem", pd.DataFrame(elem, columns=["ad_id", "adset_id", "campaign_id", "format", "video_lengths_s",
                                                     "cta_button", "asset_id", "el_hook_type"]))
    con.execute("create table main.ad_elements as select * from elem")
    con.register("bev", pd.DataFrame(bev, columns=["date", "level", "entity_id", "old_budget", "new_budget"]))
    con.execute("create table main.budget_events as select * from bev")
    con.register("orders", orders)
    con.execute("create table main.orders_enriched as select * from orders")
    con.execute("create table main.sales_calendar (event_name varchar, start_date date, end_date date, event_type varchar, "
                "is_sale boolean, discount_pct double)")
    con.close()
    return db


@pytest.fixture(scope="module")
def brand(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("oracle_brand")
    _warehouse(root)
    return root


@pytest.fixture(scope="module")
def panel(brand: Path):
    return load(brand)


def test_panel_pools_and_shapes(panel) -> None:
    assert set(panel.grids) == {"campaign", "adset", "ad"}
    assert len(panel.grids["ad"].ids) == 18 and len(panel.grids["campaign"].ids) == 3
    pools = dict(zip(panel.grids["campaign"].ids, panel.grids["campaign"].pool))
    assert pools == {"c0": "prospecting", "c1": "prospecting", "c2": "retargeting"}
    assert panel.margin[-1] == pytest.approx(0.25, abs=0.01)


def test_forecast_never_reads_after_the_origin(brand: Path, panel) -> None:
    """Change every number after day t: the forecast made at t must not move."""
    t = 300
    params = Params()
    before, _ = M.forecast(panel, t, 14, params, "ad")
    for g in panel.grids.values():
        g.revenue[:, t + 1 :] *= 7.0
        g.spend[:, t + 1 :] *= 3.0
    try:
        after, _ = M.forecast(panel, t, 14, params, "ad")
    finally:
        for g in panel.grids.values():
            g.revenue[:, t + 1 :] /= 7.0
            g.spend[:, t + 1 :] /= 3.0
    np.testing.assert_allclose(before, after)


def test_shrinkage_moves_from_parent_to_own(panel) -> None:
    t = 200
    weak = Params(ad=LevelParams(k_days=0.0, events=0.0))
    strong = Params(ad=LevelParams(k_days=1e6, events=0.0))
    own, st = M.forecast(panel, t, 7, weak, "ad")
    pulled, _ = M.forecast(panel, t, 7, strong, "ad")
    sts = M.states(panel, t, strong)
    g = panel.grids["ad"]
    parent = np.array([sts["adset"].roas[panel.grids["adset"].index[p]] for p in g.parent])
    np.testing.assert_allclose(pulled, parent, rtol=1e-3)
    assert np.std(own) > np.std(pulled)


def test_budget_curve_recovers_diminishing_returns(panel) -> None:
    el = budget.elasticity(panel)
    assert el["n"] >= 5
    assert el["raw_b"] is not None and 0.2 < el["raw_b"] < 1.0
    assert 0.3 <= el["b"] <= 1.0


def test_backtest_beats_naive_and_ranges_cover(panel) -> None:
    orig = B.origins(panel)
    sp = B.split(orig)
    assert sp["train"][-1] < sp["validation"][0] < sp["holdout"][0]
    params = Params(campaign=LevelParams(half_life=56, k_days=7, events=0), adset=LevelParams(half_life=56, k_days=14, events=0),
                    ad=LevelParams(half_life=56, k_days=14, events=0))
    cal = B.calibrate(B.run(panel, sp["validation"], params))
    hold = B.run(panel, sp["holdout"], params)
    sc = B.score(hold, cal, panel.aov_cv)
    c14 = sc["campaign:14"]
    assert c14["wape"] < c14["wape_naive7"]
    assert c14["noise_floor"] < c14["wape_naive7"]
    assert 0.5 <= c14["coverage80"] <= 1.0
    # every row is a window that starts after its origin and ends inside the data
    assert (hold["origin"] + hold["h"] < panel.n_days).all()


def test_train_promotes_only_a_winner(brand: Path, panel) -> None:
    rep = train_small(brand, panel)
    assert rep["ok"] and rep["promoted"] and rep["promotion_reason"] == "first version"
    assert store.champion(brand) is not None
    rep2 = train_small(brand, panel, quick=True)
    assert rep2["promoted"]          # same settings, re-scored
    assert {r["key"] for r in rep["ablation"]} >= {"full", "no_shrink", "no_events", "no_budget"}


def train_small(brand: Path, panel, quick: bool = False) -> dict:
    from core.oracle import train as T
    old = dict(B.GRID)
    B.GRID.update({"half_life": (14.0, 56.0), "k_days": (0.0, 14.0), "events": (0.0,), "delta": (0.0,), "tau": (14.0,),
                   "b": (1.0, 0.7), "pool_half_life": (56.0,)})
    old_rg = list(T.RANKER_GRID)
    T.RANKER_GRID[:] = [(7.0, 0.0, 0.0)]
    try:
        return T.train(brand, quick=quick, panel=panel)
    finally:
        B.GRID.clear()
        B.GRID.update(old)
        T.RANKER_GRID[:] = old_rg


def test_live_forecast_scenario_and_ledger(brand: Path, panel) -> None:
    if store.champion(brand) is None:
        train_small(brand, panel)
    f = live.forecast_level(brand, "campaign", ctx=live._ctx(brand, panel))
    assert f["ok"] and len(f["rows"]) == 3
    r = f["rows"][0]
    assert r["roas_p10"] <= r["roas"] <= r["roas_p90"]
    rt = next(x for x in f["rows"] if x["pool"] == "retargeting")
    assert rt["incremental_roas"] == pytest.approx(rt["roas"] * 0.5, abs=0.02)
    c = live._ctx(brand, panel)
    up = live.forecast_level(brand, "campaign", mults={"c1": 2.0}, ctx=c)
    base = {x["id"]: x for x in f["rows"]}
    two = next(x for x in up["rows"] if x["id"] == "c1")
    assert two["spend"] > base["c1"]["spend"] * 1.9
    assert two["roas"] < base["c1"]["roas"]               # diminishing returns from the learned curve
    curve = live.budget_curve(brand, "c1", ctx=c)
    rs = [pt["roas"] for pt in curve["points"]]
    assert rs == sorted(rs, reverse=True)
    n = live.record(brand, horizons=(7,), ctx=c)
    assert n in (3 + 6 + 18, 2 * (3 + 6 + 18))          # doubled when the learner logs its own forecast too
    assert live.score(brand, ctx=c)["scored"] == 0         # nothing has matured yet


def test_ledger_scores_a_matured_forecast(tmp_path: Path) -> None:
    """Forecast as of an earlier day, then let the data run on: the ledger scores it against what happened."""
    _warehouse(tmp_path, days=300)
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    con.execute("create table tmp_full as select * from main.meta_daily_insights")
    cut = START + timedelta(days=250)
    con.execute("delete from main.meta_daily_insights where date > ?", [cut])
    con.close()
    p_early = load(tmp_path)
    c = live._ctx(tmp_path, p_early)
    assert live.record(tmp_path, horizons=(7,), ctx=c) > 0
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    con.execute("delete from main.meta_daily_insights")
    con.execute("insert into main.meta_daily_insights select * from tmp_full")
    con.close()
    p_late = load(tmp_path)
    res = live.score(tmp_path, ctx=live._ctx(tmp_path, p_late))
    assert res["scored"] == 27
    acc = live.live_accuracy(tmp_path)
    assert acc["n"] == 27 and {b["level"] for b in acc["by"]} == {"campaign", "adset", "ad"}


def test_google_channel_is_an_empty_panel(brand: Path) -> None:
    con = duckdb.connect(str(brand / "warehouse.duckdb"), read_only=True)
    try:
        p = load_panel(con, channel="google")
    finally:
        con.close()
    assert p.is_empty()


def test_routes_hide_money(brand: Path) -> None:
    from core.console import oracle_routes as R
    for fn in (R.get_live, R.get_accuracy):
        assert fn(brand, {}, {"nomoney": True})["hidden"] is True
    assert R.get_ads(brand, {"campaign_id": "c0"}, {"nomoney": True})["hidden"] is True
    with pytest.raises(ValueError):
        R.get_ads(brand, {}, {})
    with pytest.raises(ValueError):
        R.get_live(brand, {"level": "account"}, {})


def test_learner_finds_known_signal() -> None:
    from core.oracle.learner import GBM, GBMParams
    rng = np.random.default_rng(0)
    X = rng.normal(size=(6000, 8))
    X[rng.random(X.shape) < 0.1] = np.nan
    f = np.where(np.nan_to_num(X[:, 0]) > 0.5, 0.6, -0.2)
    y = f + rng.normal(scale=0.4, size=len(f))
    m = GBM(GBMParams(n_trees=120)).fit(X[:5000], y[:5000])
    p = m.predict(X[5000:])
    assert 1 - np.var(p - f[5000:]) / np.var(f[5000:]) > 0.8
    assert int(np.argmax(m.gain)) == 0
    np.testing.assert_allclose(GBM.from_dict(m.to_dict()).predict(X[5000:]), p)


def test_features_never_read_after_the_origin(brand: Path, panel) -> None:
    from core.oracle.features import build, load_extras
    from core.oracle.panel import open_warehouse
    con = open_warehouse(brand)
    try:
        ex = load_extras(con, panel, brand)
    finally:
        con.close()
    t, h = 300, 14
    params = Params()

    def feats():
        ex.cs.clear()
        sts = M.states(panel, t, params)
        roas, _ = M.forecast(panel, t, h, params, "ad", sts=sts)
        X, names, groups = build(panel, ex, t, "ad", h, sts["ad"], sts, roas, np.full(len(roas), 1000.0))
        return X, names, groups

    before, names, groups = feats()
    assert len(names) == before.shape[1] and {"recent", "funnel", "store", "season", "creative"} <= set(groups)
    saved = {k: v.copy() for k, v in ex.funnel["ad"].items()}
    for g in panel.grids.values():
        g.revenue[:, t + 1 :] *= 5.0
    ex.store_rev[t + 1 :] *= 5.0
    for v in ex.funnel["ad"].values():
        v[:, t + 1 :] *= 5.0
    try:
        after, _, _ = feats()
    finally:
        for g in panel.grids.values():
            g.revenue[:, t + 1 :] /= 5.0
        ex.store_rev[t + 1 :] /= 5.0
        ex.funnel["ad"] = saved
    np.testing.assert_allclose(np.nan_to_num(before, nan=-9), np.nan_to_num(after, nan=-9))


def test_stack_scores_on_the_holdout(brand: Path, panel) -> None:
    from core.oracle import stack as S
    from core.oracle.features import load_extras
    from core.oracle.panel import open_warehouse
    con = open_warehouse(brand)
    try:
        ex = load_extras(con, panel, brand)
    finally:
        con.close()
    sp = B.split(B.origins(panel))
    params = Params()
    data = {k: S.dataset(panel, ex, sp[k], params, horizons=(14,)) for k in ("train", "validation", "holdout")}
    r = S.evaluate(panel, ex, params, sp, data=data)
    assert r["n_trees"] in S.TREE_STEPS and set(r["holdout"]) == set(r["structural"])
    assert r["mean"] < r["mean_structural"] * 1.25      # the learner may not wreck a good forecast
    vals = S.group_value(panel, ex, params, sp, r, data)
    assert {v["group"] for v in vals} >= {"recent", "season"}


def test_champion_and_challenger_are_scored_side_by_side(tmp_path: Path, monkeypatch) -> None:
    """Train (so a learner exists), forecast, let the data run on, score: both models are judged on the same windows."""
    from core.oracle import stack
    from core.oracle.stack import load_learned
    # the synthetic brand has nothing for a learner to find, so make it use one data source anyway
    monkeypatch.setattr(stack, "select_groups", lambda *a, **k: (("recent",), 1.0))
    _warehouse(tmp_path, days=330)
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    con.execute("create table tmp_full as select * from main.meta_daily_insights")
    con.execute("delete from main.meta_daily_insights where date > ?", [START + timedelta(days=300)])
    con.close()
    p = load(tmp_path)
    rep = train_small(tmp_path, p)
    lr = load_learned(tmp_path)
    assert rep["learned"]["ok"] and lr is not None and lr["alpha"] <= 0.5 and not lr["live_champion"]
    assert live.record(tmp_path, horizons=(7,), ctx=live._ctx(tmp_path, p)) == 2 * 27
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    con.execute("delete from main.meta_daily_insights")
    con.execute("insert into main.meta_daily_insights select * from tmp_full")
    con.close()
    assert live.score(tmp_path, ctx=live._ctx(tmp_path, load(tmp_path)))["scored"] == 54
    acc = live.live_accuracy(tmp_path)
    assert {m["model"] for m in acc["by_model"]} == {"oracle", "learned"} and sum(b["n"] for b in acc["by"]) == 27
    ch = live.champion_check(tmp_path, min_pairs=10)
    assert ch["pairs"] == 27 and isinstance(ch["learned_in_charge"], bool)
