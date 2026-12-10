"""Early signals (docs/prds/22-PRD-EARLY-SIGNALS.md) on a synthetic brand with a planted signal.

Each ad has a true 'page views that added to cart' rate; its later ROAS follows that rate. Every other early number
(click-through rate, CPM, page-load share, checkout share, frequency, early ROAS) is drawn independently of the
later ROAS, so it is pure noise for the target."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from core.oracle import early_signals as E

START = date(2025, 1, 1)
N_ADS = 320
RUN_DAYS = 40
BE = 2.5
FORMATS = ["video"] * 140 + ["single_image"] * 120 + ["carousel"] * 45 + ["catalog_dpa"] * 15
NOISE = ("ctr", "cpm", "cpc", "lpv_rate", "cost_per_lpv", "ic_rate", "frequency", "early_roas")


def _brand(root: Path, seed: int = 7) -> Path:
    rng = np.random.default_rng(seed)
    rows, cre, vid = [], [], []
    for i in range(N_ADS):
        aid = f"ad{i:03d}"
        start = i % 280
        ctr = float(np.exp(rng.normal(np.log(0.012), 0.4)))
        cpm = float(np.exp(rng.normal(np.log(120.0), 0.4)))
        lpv_rate = float(rng.uniform(0.6, 0.9))
        atc_rate = float(np.exp(rng.normal(np.log(0.05), 0.5)))       # the planted signal
        ic_rate = float(rng.uniform(0.3, 0.6))
        freq = float(rng.uniform(1.0, 1.6))
        roas_true = 3.0 * (atc_rate / 0.05) * float(np.exp(rng.normal(0.0, 0.25)))
        fmt = FORMATS[i]
        cre.append((aid, f"Ad {i}", fmt, f"c{i % 4}"))
        for d in range(RUN_DAYS):
            day = START + timedelta(days=start + d)
            sp = 5000.0 * float(rng.uniform(0.8, 1.2))
            imp = int(sp / cpm * 1000)
            clk = int(rng.poisson(imp * ctr))
            lpv = int(rng.binomial(clk, lpv_rate))
            atc = 0 if i == 0 else int(rng.binomial(lpv, atc_rate))     # ad000 never adds to cart
            ic = int(rng.binomial(atc, ic_rate))
            # the first week's value is noise; afterwards the ad earns its true ROAS
            roas_d = float(np.exp(rng.normal(np.log(3.0), 0.8))) if d < 7 else roas_true * float(rng.uniform(0.9, 1.1))
            val = sp * roas_d
            rows.append(("ad", aid, aid, f"c{i % 4}", f"s{i % 8}", aid, day, sp, imp, int(imp / freq), clk, lpv, atc,
                         ic, val / 2000.0, val, None, False))
            if fmt == "video":
                vid.append((str(day), aid, int(imp * 0.3), 2.0 + i % 7, f"Ad {i}"))
    df = pd.DataFrame(rows, columns=["level", "entity_id", "entity_name", "campaign_id", "adset_id", "ad_id", "date",
                                     "spend", "impressions", "reach", "link_clicks", "landing_page_views",
                                     "add_to_cart", "initiate_checkout", "purchases", "purchase_value", "thruplays",
                                     "is_promo_day"])
    df["thruplays"] = df["thruplays"].astype("float64")
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.register("df", df)
    con.execute("create table main.meta_daily_insights as select * from df")
    con.register("cre", pd.DataFrame(cre, columns=["ad_id", "ad_name", "format", "campaign_id"]))
    con.execute("create table main.meta_creatives as select * from cre")
    con.close()
    (root / "meta").mkdir()
    pd.DataFrame(vid, columns=["date_start", "ad_id", "video_plays", "video_avg_watch_time_s", "ad_name"]).to_csv(
        root / "meta" / "insights_ad_daily.csv", index=False)
    return root


@pytest.fixture(scope="module")
def brand(tmp_path_factory) -> Path:
    return _brand(tmp_path_factory.mktemp("early_brand"))


@pytest.fixture(scope="module")
def res_all(brand: Path) -> dict:
    return E.early_signals(brand, "all", "roas", 3, 28, breakeven=BE)


def test_t_pvalues_match_the_t_distribution() -> None:
    assert E.t_pvalue(2.0, 10) == pytest.approx(0.0734, abs=5e-4)
    assert E.t_pvalue(1.96, 1e6) == pytest.approx(0.05, abs=5e-4)
    assert E.t_pvalue(2.228, 10) == pytest.approx(0.05, abs=5e-4)
    assert E.t_pvalue(0.0, 5) == pytest.approx(1.0)
    assert E.t_pvalue(1.0, 1) == pytest.approx(0.5, abs=1e-9)     # Cauchy: P(|T| > 1) = 1/2
    assert E.betainc(2.0, 3.0, 0.4) == pytest.approx(0.5248, abs=1e-4)


def test_wls_and_cv_on_a_known_line() -> None:
    rng = np.random.default_rng(1)
    x = rng.normal(size=500)
    y = 1.0 + 2.0 * x + rng.normal(scale=0.5, size=500)
    X = np.column_stack([np.ones(500), x])
    r = E.wls(X, y, np.ones(500))
    assert r["beta"] == pytest.approx([1.0, 2.0], abs=0.1)
    assert r["p"][1] < 1e-10
    assert 0.9 < E.cv_r2(X, y, np.ones(500), E.make_folds(500)) <= r["r2"]
    assert E.max_vif(np.column_stack([x, x + rng.normal(scale=0.1, size=500)]), np.ones(500)) > 50


def test_zero_denominators_are_missing_not_zero(brand: Path) -> None:
    A = E.build_ads(E.load_base(brand), 3, 28)
    row = A.loc["ad000"]
    assert np.isnan(row["cost_per_atc"]) and np.isnan(row["ic_rate"]) and np.isnan(row["cost_per_ic"])
    assert row["atc_rate"] == 0.0 and row["atc_per_1k"] == 0.0


def test_windows_never_overlap(brand: Path) -> None:
    base = E.load_base(brand)
    A = E.build_ads(base, 3, 28)
    d = base["days"]
    one = d[d["ad_id"] == "ad005"].sort_values("date")
    assert A.loc["ad005", "e_spend"] == pytest.approx(one["spend"].iloc[:3].sum())
    assert A.loc["ad005", "o_spend"] == pytest.approx(one["spend"].iloc[3:31].sum())


def test_planted_signal_ranks_first_and_is_in_the_best_set(res_all: dict) -> None:
    assert res_all["ok"] and res_all["data"]["ads_used"] >= 300
    assert res_all["singles"][0]["feature"] == "atc_rate"
    assert res_all["singles"][0]["better"] == "higher"
    assert res_all["singles"][0]["cv_r2"] > 0.4
    assert "atc_rate" in res_all["headline"]["features"]
    assert res_all["combos"]["1"][0]["features"] == ["atc_rate"]
    assert res_all["headline"]["strength"] in ("moderate", "strong")
    assert res_all["watch"][0]["feature"] == "atc_rate"
    q = res_all["watch"][0]["quartiles"]
    assert q[3]["beat_be_share"] > q[0]["beat_be_share"]


def test_noise_features_explain_nothing(res_all: dict) -> None:
    by = {s["feature"]: s for s in res_all["singles"]}
    for f in NOISE:
        assert by[f]["cv_r2"] <= 0.02, (f, by[f]["cv_r2"])


def test_plain_line_uses_the_fitted_numbers(res_all: dict) -> None:
    w = res_all["watch"][0]
    q = w["quartiles"]
    assert f"{round(q[3]['beat_be_share'] * 100)}% of these ads beat break-even" in w["line"]
    assert f"against {round(q[0]['beat_be_share'] * 100)}%" in w["line"]
    assert w["good_above"] is not None and w["bad_below"] is not None
    assert f"{round(res_all['headline']['cv_r2'] * 100)}%" in res_all["headline"]["text"]


def test_too_few_ads(brand: Path) -> None:
    r = E.early_signals(brand, "catalog", "roas", 3, 28, breakeven=BE)
    assert r["headline"] == {"text": "Only 15 catalog ads qualify; at least 25 are needed.", "features": [],
                             "cv_r2": None, "strength": "none"}
    assert r["singles"] == [] and r["watch"] == [] and r["scatter"] is None
    assert r["combos"] == {"1": [], "2": [], "3": []}
    assert {c["segment"] for c in r["compare"]} == {"all", "video", "static", "carousel"}
    seg = {s["id"]: s for s in r["options"]["segments"]}
    assert seg["catalog"]["enough"] is False and seg["video"]["enough"] is True


def test_video_segment_reads_the_landing_file(brand: Path) -> None:
    r = E.early_signals(brand, "video", "roas", 3, 28, breakeven=BE)
    feats = {s["feature"] for s in r["singles"]}
    assert {"hook_rate", "avg_watch_s"} <= feats and "hold_rate" not in feats   # no thruplays in this warehouse
    assert r["singles"][0]["feature"] == "atc_rate"


def test_no_breakeven_hides_profit_targets(brand: Path) -> None:
    r = E.early_signals(brand, "all", "revenue", 3, 28, breakeven=None)
    assert {t["id"] for t in r["options"]["targets"]} == {"roas", "revenue", "purchases"}
    with pytest.raises(ValueError):
        E.early_signals(brand, "all", "profit", 3, 28, breakeven=None)


def test_route_contract_and_cache(brand: Path, monkeypatch) -> None:
    from core.console import oracle_routes as R
    from core.engine import ad_analytics
    monkeypatch.setattr(ad_analytics, "breakeven", lambda root: BE)
    assert R.get_early_signals(brand, {}, {"nomoney": True})["hidden"] is True
    with pytest.raises(ValueError):
        R.get_early_signals(brand, {"window": "4"}, {})
    r = R.get_early_signals(brand, {"segment": "video", "target": "roas", "window": "3", "horizon": "28",
                                    "campaign_ids": "", "fresh": "1"}, {})
    assert set(E.payload_keys()) <= set(r)
    assert r["params"] == {"segment": "video", "target": "roas", "window": 3, "horizon": 28, "campaign_ids": [],
                           "level": "ad"}
    assert {"segments", "targets", "windows", "horizons"} <= set(r["options"])
    assert {"first_day", "last_day", "ads_seen", "ads_used", "breakeven_roas", "min_early_spend", "min_outcome_spend",
            "excluded"} <= set(r["data"])
    assert {"too_little_early_spend", "too_little_outcome_spend", "outcome_window_not_complete",
            "other_segment"} <= set(r["data"]["excluded"])
    assert r["data"]["ads_seen"] == r["data"]["ads_used"] + sum(r["data"]["excluded"].values())
    assert {"text", "features", "cv_r2", "strength"} <= set(r["headline"])
    assert {"feature", "label", "better", "unit", "good_below", "bad_above", "line", "quartiles"} <= set(r["watch"][0])
    assert {"q", "lo", "hi", "ads", "median_outcome_roas", "beat_be_share"} <= set(r["watch"][0]["quartiles"][0])
    assert {"feature", "label", "better", "unit", "r2", "cv_r2", "spearman", "p", "n", "coef",
            "control"} <= set(r["singles"][0])
    c = r["combos"]["2"][0]
    assert {"features", "cv_r2", "r2", "adj_r2", "n", "max_vif", "terms"} <= set(c)
    assert {"feature", "std_coef", "p"} <= set(c["terms"][0])
    assert {"feature", "label", "unit", "points"} <= set(r["scatter"])
    assert {"ad_id", "ad_name", "x", "y", "spend", "beat_be"} <= set(r["scatter"]["points"][0])
    assert {"segment", "label", "ads", "best_single", "best_single_cv_r2", "best_set",
            "best_set_cv_r2"} <= set(r["compare"][0])
    assert r["cached"] is False
    again = R.get_early_signals(brand, {"segment": "static"}, {})       # written by the first call
    assert again["cached"] is True and again["params"]["segment"] == "static"
    assert list((brand / "outputs" / "oracle" / "early_signals").glob("*.json"))
    sub = R.get_early_signals(brand, {"campaign_ids": "c0,c1", "fresh": "1"}, {})
    assert sub["data"]["excluded"]["other_campaign"] == N_ADS // 2


# ------------------------------------------------------------------------------------------- the Basic view

def test_basic_ranks_the_planted_signal_first_and_noise_low(res_all: dict) -> None:
    b = res_all["basic"]
    assert b["enough"] and b["units"] == res_all["data"]["ads_used"]
    rows = {r["feature"]: r for r in b["correlations"]}
    top = b["correlations"][0]
    assert top["feature"] == "atc_rate" and top["rho"] > 0.5 and top["link"] == "strong" and top["better"] == "higher"
    for f in ("ctr", "cpm", "lpv_rate", "ic_rate", "frequency"):
        assert abs(rows[f]["rho"]) < 0.2, (f, rows[f]["rho"])
    # the quarters climb with the planted rate: the top quarter beats the typical ad far more often than the bottom
    q = top["quartiles"]
    assert q[3]["good_share"] > 0.8 and q[0]["good_share"] < 0.2
    assert "Those with more page views adding to cart tend to earn a higher ROAS later" in top["line"]
    assert set(b["dots"]["x"]) == set(rows) and len(b["dots"]["units"]) == b["units"]


def test_basic_red_flags_use_only_numbers_known_before_a_sale_and_hold_on_newer_ads(res_all: dict) -> None:
    f = res_all["basic"]["flags"]
    feats = [x["feature"] for x in f["rule"]]
    assert feats[0] in ("atc_rate", "atc_per_1k", "cost_per_atc") and "early_roas" not in feats
    assert all(E.STAGE[x] in E.FLAG_STAGES for x in feats) and len(feats) <= E.MAX_FLAGS
    b0, b_last = f["buckets"][0], [x for x in f["buckets"] if x["ads"]][-1]
    assert b0["good_share"] > b_last["good_share"]
    assert sum(x["ads"] for x in f["buckets"]) == res_all["basic"]["units"]
    c = f["check"]
    assert c["held"] is True and c["train"] + c["test"] == res_all["basic"]["units"]
    assert c["line"].startswith(f"Checked on the newest {c['test']} ads, with the rule built only on the older")


def test_basic_flag_counting_and_link_words() -> None:
    Q = pd.DataFrame({"ctr": [0.01, 0.02, np.nan, 0.005], "cpm": [100.0, 300.0, 300.0, 50.0]})
    rule = [{"feature": "ctr", "side": "below", "cut": 0.01}, {"feature": "cpm", "side": "above", "cut": 200.0}]
    flags, seen = E.count_flags(Q, rule)
    assert flags.tolist() == [1, 1, 1, 1] and seen.tolist() == [2, 2, 1, 2]
    assert E.link_word(0.45, 0.001) == "strong" and E.link_word(0.3, 0.01) == "moderate"
    assert E.link_word(-0.12, 0.01) == "weak" and E.link_word(0.6, 0.2) == "none"


def test_basic_too_few_and_levels(brand: Path) -> None:
    r = E.early_signals(brand, "catalog", "roas", 3, 28, breakeven=BE)
    assert r["basic"]["enough"] is False and r["basic"]["correlations"] == [] and r["basic"]["flags"] is None
    assert r["basic"]["headline"]["text"] == "Only 15 catalog ads qualify; at least 25 are needed."
    assert {x["segment"] for x in r["basic"]["compare"]["rows"]} == {"all", "video", "static", "carousel"}
    assert [x["id"] for x in r["options"]["levels"]] == ["ad", "adset", "campaign"]
    with pytest.raises(FileNotFoundError):      # this warehouse has ad rows only
        E.early_signals(brand, "all", "roas", 3, 28, breakeven=BE, level="campaign", fresh=True)
    with pytest.raises(ValueError):
        E.early_signals(brand, "all", "roas", 3, 28, breakeven=BE, level="account")
