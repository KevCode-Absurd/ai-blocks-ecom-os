"""Phase 3 exit gate: seasonality, per-format creative models and the stress grid run deterministically, find effects
planted in made-up data, and keep sale days apart from everyday baselines."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SK = ROOT / "agents/d2c-meta-media-buyer/skills"


def _script(rel: str):
    import sys
    sys.path.insert(0, str((SK / rel).parent))
    spec = importlib.util.spec_from_file_location(rel.replace("/", "_"), SK / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sea = _script("data-analyst/scripts/seasonality.py")
fmt = _script("creative-intel/scripts/creative_format_models.py")


def seasonal_brand(root: Path) -> Path:
    """Two full years. April sells 40% more per day, Saturdays 30% more, a 10-day sale each November sells 5x,
    and orders follow Meta spend by 2 days."""
    for d in ("inputs", "meta", "outputs"):
        (root / d).mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(3)
    days = pd.date_range("2024-01-01", "2025-12-31")
    spend = 10000 * (1 + 0.5 * rng.standard_normal(len(days)).clip(-1.5, 1.5))
    sale = ((days.month == 11) & (days.day <= 10))
    rows, oid = [], 0
    for i, day in enumerate(days):
        lam = 6 * (1.4 if day.month == 4 else 1) * (1.3 if day.day_of_week == 5 else 1) * (5 if sale[i] else 1)
        lam *= 1 + 0.4 * (spend[i - 2] / 10000 - 1) if i >= 2 else 1
        for _ in range(rng.poisson(max(lam, 0.1))):
            oid += 1
            rows.append({"order_id": oid, "line_id": 1, "customer_id": f"c{rng.integers(0, 3000)}", "order_ts": day, "sku": "R-1",
                         "product_name": "r", "product_group": "Gold", "product_type": "Rings", "quantity": 1, "price": 10000.0,
                         "discount": 0.0, "payment_mode": "prepaid", "status": "completed", "returned": False, "refund": 0})
    pd.DataFrame(rows).to_csv(root / "inputs/order_lines.csv", index=False)
    pd.DataFrame({"product_group": ["*"], "product_type": ["*"], "gross_margin_pct": [30]}).to_csv(root / "inputs/category_margins.csv", index=False)
    pd.DataFrame({"event_name": ["Sale 24", "Sale 25"], "start_date": ["2024-11-01", "2025-11-01"], "end_date": ["2024-11-10", "2025-11-10"],
                  "event_type": ["sale"] * 2, "is_sale": [True] * 2, "status": ["confirmed"] * 2}).to_csv(root / "inputs/sales_calendar.csv", index=False)
    pd.DataFrame({"date_start": days.strftime("%Y-%m-%d"), "spend": spend.round(2), "purchases": 3.0, "purchase_value": spend * 3,
                  "impressions": (spend * 30).round()}).to_csv(root / "meta/insights_account_daily.csv", index=False)
    return root


def test_seasonality_finds_planted_month_weekday_and_lag_and_ignores_sale_spikes(tmp_path):
    root = seasonal_brand(tmp_path)
    r = sea.run(str(root))
    mo = pd.DataFrame(r["monthly"]).set_index("month_name")
    assert mo.demand_orders_idx.idxmax() == "Apr" and mo.loc["Apr", "demand_orders_idx"] > 1.25
    assert mo.loc["Nov", "demand_orders_idx"] < 1.15          # 5x sale days are excluded from the everyday index
    assert mo.loc["Nov", "sale_days_per_year"] == 10
    wd = pd.DataFrame(r["weekday"]).set_index("day")
    assert wd.orders_idx.idxmax() == "Sat"
    lag = pd.DataFrame(r["lag"]).dropna()
    assert int(lag.sort_values("corr").iloc[-1].lag_days) == 2
    assert r["years_used"] == ["2024", "2025"] and r["sale_days"] == 20


def test_seasonality_is_deterministic(tmp_path):
    root = seasonal_brand(tmp_path)
    a = json.dumps(sea.run(str(root)), sort_keys=True, default=str)
    b = json.dumps(sea.run(str(root)), sort_keys=True, default=str)
    assert a == b


def test_format_model_recovers_a_planted_trait_and_merges_twins():
    rng = np.random.default_rng(5)
    n = 120
    d = pd.DataFrame({"copy_founder": rng.random(n) < 0.4, "copy_offer": rng.random(n) < 0.5,
                      "product_category": rng.choice(["rings", "chains"], n), "copy_occasion": "none",
                      "role": rng.choice(["prospecting", "retargeting"], n), "year": rng.choice(["2024", "2025"], n),
                      "sale_share": rng.random(n), "spend": rng.uniform(1e4, 1e5, n)})
    d["copy_twin"] = d.copy_founder                                     # the same ads: must merge, not double count
    d["poas"] = np.exp(np.log(0.6) + 0.5 * d.copy_founder + 0.1 * rng.standard_normal(n))
    traits = fmt.candidate_traits(d)
    assert ("copy_founder", "True (same ads as copy_twin=True)") in traits
    res = fmt.fit(d, traits, "poas", reps=200, fdr=0.1)
    t = {x["trait"].split(" (")[0]: x for x in res["traits"]}
    assert t["copy_founder=True"]["firm"] and 1.45 < t["copy_founder=True"]["times"] < 1.85   # exp(0.5) = 1.65
    assert not t["copy_offer=True"]["firm"]
    assert "control sale_share" in res["controls"]
    again = fmt.fit(d, traits, "poas", reps=200, fdr=0.1)
    assert again["traits"] == res["traits"]                             # fixed seed: same ranges every run


def test_sale_share_follows_the_campaign_days(tmp_path):
    for d in ("inputs", "meta", "outputs"):
        (tmp_path / d).mkdir()
    days = pd.date_range("2025-10-01", "2025-10-31")
    pd.DataFrame({"date_start": days.strftime("%Y-%m-%d"), "campaign_id": "1", "campaign_name": "c", "spend": 100.0,
                  "purchases": 1, "purchase_value": 300}).to_csv(tmp_path / "meta/insights_campaign_daily.csv", index=False)
    pd.DataFrame({"month": ["2025-10"], "ad_id": ["A"], "campaign_id": ["1"], "spend": [3100.0]}).to_csv(
        tmp_path / "meta/insights_ad_monthly.csv", index=False)
    pd.DataFrame({"event_name": ["S"], "start_date": ["2025-10-01"], "end_date": ["2025-10-10"], "is_sale": [True],
                  "status": ["confirmed"]}).to_csv(tmp_path / "inputs/sales_calendar.csv", index=False)
    from core.engine.workspace import Workspace
    share = fmt.sale_share(Workspace(tmp_path), pd.Series(["A"]))
    assert abs(share.iloc[0] - 10 / 31) < 1e-9
