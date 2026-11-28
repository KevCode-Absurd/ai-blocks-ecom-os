"""Metabase daily pull: cards per day -> store_daily.csv, SKU lines after the last export day, the month's row rebuilt."""

from datetime import date
from pathlib import Path

import pandas as pd

from core.connect import metabase
from core.engine.cost_index import update_daily

CFG = {"url": "https://mb.example", "dashboard": 6, "date_param": "p1",
       "cards": {"sales_by_type": [1, 11], "orders_by_payment": [2, 12], "refunds": [3, 13], "sku_lines": [[4, 14]]}}


class FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, url, json):
        self.calls.append(url)
        card = int(url.rsplit("/card/", 1)[1].split("/")[0])
        rows = {11: [["Custom Made", 100.0, 100.0, 1], ["Stock", 300.0, 150.0, 2]], 12: [["Razor Pay", 2], ["Cash on Delivery", 1]],
                13: [[50]], 14: [[200, "Gold", "SKU-1", "Gold Ring", 1], [100, "Gold,Gold", "SKU-2", "Gold Chain ", 2]]}[card]

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return {"data": {"rows": rows}}
        return R()


def _brand(tmp: Path) -> Path:
    (tmp / "inputs").mkdir(parents=True)
    pd.DataFrame([{"order_id": "1", "line_id": "1", "customer_id": "x", "order_ts": "2026-11-01", "sku": "A", "price": "5"}]).to_csv(
        tmp / "inputs" / "order_lines.csv", index=False)
    pd.DataFrame([{"month": "2026-11", "sales": "1", "orders": "1", "items": "1", "refunds": "0", "net_sales": "1"}]).to_csv(
        tmp / "inputs" / "store_monthly.csv", index=False)
    return tmp


def test_pull_and_land(tmp_path):
    root = _brand(tmp_path)
    c = FakeClient()
    payload = metabase.pull(CFG, {}, date(2026, 11, 1), date(2026, 11, 2), client=c)
    assert len(c.calls) == 8                                   # 4 cards x 2 days
    assert payload["daily"][0][:5] == ["2026-11-01", 400.0, 3, 100.0, 50]
    res = metabase.land(root, payload)
    d = pd.read_csv(root / "inputs" / "store_daily.csv")
    assert list(d.date) == ["2026-11-01", "2026-11-02"] and d.net_sales.tolist() == [350.0, 350.0]
    lines = pd.read_csv(root / "inputs" / "order_lines.csv", dtype=str)
    mb = lines[lines.order_id.str.startswith("mb-")]
    assert len(mb) == 2 and set(mb.order_ts) == {"2026-11-02"}   # the export already covers 1 Nov
    m = pd.read_csv(root / "inputs" / "store_monthly.csv").iloc[0]
    assert m.sales == 800 and m.orders == 6 and m.refunds == 100
    assert res["monthly"].startswith("2026-11")
    again = metabase.land(root, payload)                       # same pull twice changes nothing
    assert again["daily"]["added"] == 0 and again["lines"]["added"] == 0


def test_fetch_without_sign_in_skips(tmp_path):
    root = _brand(tmp_path)
    out = metabase.fetch(root, {"store": {"metabase": CFG}}, date(2026, 11, 3))
    assert "no Metabase sign-in" in out["skipped"]


def test_daily_metal_prices_append(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "cost_index_rules.yaml").write_text("as_of: 2026-11-25\nrules: []\nfetch:\n  gold: {symbol: G, per_troy_oz: 1}\n",
                                                  encoding="utf-8")
    pd.DataFrame({"week": ["2020-01-06"], "gold": [10.0]}).to_csv(inputs / "cost_index_weekly.csv", index=False)
    days = pd.date_range(pd.Timestamp.now().normalize() - pd.Timedelta(days=3), periods=3)
    out = update_daily(tmp_path, fetch=lambda s, start: pd.Series([1.0, 2.0, 3.0], index=days))
    w = pd.read_csv(inputs / "cost_index_weekly.csv")
    assert len(w) == 4 and w.gold.iloc[-1] == 3.0 and out["gold"] == 3.0
    bad = update_daily(tmp_path, fetch=lambda s, start: (_ for _ in ()).throw(OSError("offline")))
    assert "not reachable" in bad["skipped"] and len(pd.read_csv(inputs / "cost_index_weekly.csv")) == 4


def test_gold_check_sheet_vs_market(tmp_path):
    from core.connect.sync import gold_check, waiting
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    pd.DataFrame({"week": ["2026-11-25", "2026-11-27"], "gold_inr_10g": [111700.0, 115583.0]}).to_csv(
        inputs / "cost_index_weekly.csv", index=False)
    live = pd.DataFrame({"sku": ["A", "B"], "index": ["gold_inr_10g"] * 2, "rate_today": ["115000", "115000"],
                         "rate_source": ["live", "live"]})
    g = gold_check(tmp_path, live)["gold_inr_10g"]
    assert g["ok"] and g["agent_rate"] == 115583.0 and abs(g["gap_pct"] + 0.5) < 0.1
    stale = live.assign(rate_today="111703.64", rate_source="none")   # Google Finance gave nothing: 25 Nov fallback
    g2 = gold_check(tmp_path, stale)
    assert not g2["gold_inr_10g"]["ok"]
    conn = {"store": {"revenue_basis": "x"}, "meta": {"route": "api"}}
    msgs = waiting(tmp_path, conn, {"gold_check": g2, "margin_mode": "POAS_EXACT"})
    assert any("no live price" in m for m in msgs)
    assert gold_check(tmp_path, pd.DataFrame({"sku": ["A"], "unit_cogs": ["1"]})) is None


def test_repull_replaces_lines_never_doubles(tmp_path):
    root = _brand(tmp_path)
    first = metabase.pull(CFG, {}, date(2026, 11, 1), date(2026, 11, 3), client=FakeClient())
    metabase.land(root, first)
    again = metabase.pull(CFG, {}, date(2026, 11, 2), date(2026, 11, 3), client=FakeClient())   # shifted window
    metabase.land(root, again)
    lines = pd.read_csv(root / "inputs" / "order_lines.csv", dtype=str)
    mb = lines[lines.order_id.str.startswith("mb-")]
    assert len(mb) == 4 and not mb.order_id.duplicated().any()          # 2 SKUs x 2 days after the export, once each
    history = {"daily": first["daily"], "sku_lines": [], "sku_from": ""}  # a totals-only pull never wipes SKU lines
    metabase.land(root, history)
    assert len(pd.read_csv(root / "inputs" / "order_lines.csv", dtype=str).query("order_id.str.startswith('mb-')")) == 4
