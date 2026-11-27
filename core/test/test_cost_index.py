import pandas as pd

from core.engine.cost_index import CostIndex, build_weekly, fit


def _ci(share=0.8):
    weekly = pd.DataFrame({"gold": [50.0, 75.0, 100.0]}, index=pd.to_datetime(["2024-01-01", "2025-01-06", "2026-11-23"]))
    rules = [{"name": "stone", "index": "gold", "share": 0.5, "sku": "CS"},
             {"name": "plain", "index": "gold", "share": share, "product_group": "Gold"}]
    return CostIndex(weekly, rules, pd.Timestamp("2026-11-25"), 0.1)


def test_old_orders_get_the_cost_of_their_own_week():
    ci = _ci()
    df = pd.DataFrame({"sku": ["GH-1", "GHCS-2", "TOP-3", "GH-4"], "product_group": ["Gold", "Gold", "Women", "Gold"],
                       "product_type": ["Rings"] * 4,
                       "order_ts": pd.to_datetime(["2024-03-01", "2024-03-01", "2024-03-01", "2026-11-24"])})
    f, rule = ci.factor(df)
    assert list(rule) == ["plain", "stone", "", "plain"]
    assert abs(f[0] - (1 - 0.8 + 0.8 * 0.5)) < 1e-9      # gold was half of today's price
    assert abs(f[1] - (1 - 0.5 + 0.5 * 0.5)) < 1e-9      # stones: only half the cost follows gold
    assert f[2] == 1.0 and abs(f[3] - 1.0) < 1e-9          # no rule; today's week
    lo, _ = ci.factor(df, -0.1)
    assert lo[0] > f[0]                                    # less gold in the cost -> less of a discount in the past


def test_fit_finds_the_share_that_keeps_cost_to_price_flat():
    ci = _ci(share=0.3)
    rows = []
    for d, idx in (("2024-03-01", 50.0), ("2025-03-01", 75.0), ("2026-11-24", 100.0)):
        for i in range(15):
            # true cost then = 70 x (0.2 + 0.8 x gold then / gold now); price always cost / 0.7
            rows.append({"sku": f"GH-{i}", "product_group": "Gold", "product_type": "Rings", "order_ts": pd.Timestamp(d),
                         "price": 70 * (0.2 + 0.8 * idx / 100) / 0.7, "discount": 0.0, "quantity": 1})
    lines = pd.DataFrame(rows)
    out = fit(ci, lines, pd.Series(70.0, index=[f"GH-{i}" for i in range(15)]))
    plain = next(r for r in out if r["rule"] == "plain")
    assert plain["fitted_share"] == 0.8


def test_weekly_series_applies_fx_unit_and_the_duty_in_force():
    weeks = pd.to_datetime(["2024-07-15", "2024-07-29"])
    fake = {"GC=F": pd.Series([2000.0, 2000.0], index=weeks), "USDINR=X": pd.Series([80.0, 80.0], index=weeks)}
    spec = {"g": {"symbol": "GC=F", "fx": "USDINR=X", "per_troy_oz": 0.5, "duty": [["2022-07-01", 0.15], ["2024-07-23", 0.06]]}}
    w = build_weekly(spec, fetch=lambda s, start: fake[s])
    assert list(w.g) == [2000 * 80 * 0.5 * 1.15, 2000 * 80 * 0.5 * 1.06]
