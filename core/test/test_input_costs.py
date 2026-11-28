"""Input costs and hedging (core/engine/input_costs.py), on small made-up brands in tmp folders only.

Each test brand sells one gold line a day: 10 units of gold (price units of 10 g) whose booked cost follows the gold
price fully (share 1.0 in the cost index rules), sold at 1,500. Gross profit on a day = 1,500 - 10 x gold price."""

from pathlib import Path

import duckdb
import pandas as pd
import pytest
import yaml

from core.engine import input_costs as ic

REAL = Path(__file__).resolve().parents[2] / "clients" / "brand-01" / "inputs" / "hedges.yaml"
LAST = pd.Timestamp("2026-11-27")


@pytest.fixture(autouse=True, scope="module")
def _real_brand_untouched():
    before = REAL.stat().st_mtime if REAL.exists() else None
    yield
    assert (REAL.stat().st_mtime if REAL.exists() else None) == before, "a test wrote hedges.yaml into the real brand"


def make_brand(root: Path, old=100.0, new=90.0, days=60, materials=None, spend=100.0, value=1000.0) -> Path:
    """`old` gold price until 30 days before LAST, `new` for the last 30 days."""
    inputs = root / "inputs"
    inputs.mkdir(parents=True)
    dates = pd.date_range(LAST - pd.Timedelta(days=days - 1), LAST, freq="D")
    price = pd.Series([new if d > LAST - pd.Timedelta(days=30) else old for d in dates], index=dates)
    pd.DataFrame({"week": dates, "gold_inr_10g": price.values, "silver_inr_kg": 1000.0}).to_csv(inputs / "cost_index_weekly.csv", index=False)
    (inputs / "cost_index_rules.yaml").write_text(yaml.safe_dump({
        "as_of": str(LAST.date()), "band": 0.1,
        "rules": [{"name": "plain_gold", "index": "gold_inr_10g", "share": 1.0, "product_group": "Gold"}]}), encoding="utf-8")
    (inputs / "input_materials.yaml").write_text(yaml.safe_dump({"inputs": materials or [
        {"name": "Gold", "key": "gold", "series": "gold_inr_10g", "unit": "10 g", "qty_unit": "g", "qty_per_price_unit": 10, "share": "rules"}]}),
        encoding="utf-8")
    lines = pd.DataFrame({"order_id": [f"o{i}" for i in range(days)], "order_date": dates, "sku": "GH-1", "product_group": "Gold",
                          "product_type": "Rings", "quantity": 1, "price": 1500.0, "net_revenue": 1500.0,
                          "product_gp": 1500.0 - 10 * price.values, "gross_profit": 1500.0 - 10 * price.values, "returned": False})
    meta = pd.DataFrame({"date": dates, "level": "account", "entity_id": "act", "entity_name": "acct", "spend": spend, "purchase_value": value})
    camp = meta.assign(level="campaign", entity_id="c1", entity_name="Campaign one")
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.register("l", lines)
    con.register("m", pd.concat([meta, camp]))
    con.execute("CREATE TABLE orders_enriched AS SELECT * FROM l")
    con.execute("CREATE TABLE meta_daily_insights AS SELECT * FROM m")
    con.close()
    return root


def test_trends_price_change_and_gp_effect(tmp_path):
    b = ic.Book.load(make_brand(tmp_path / "b"))
    t = ic.trends(b)[0]
    assert t["price_now"] == 90 and t["booked"]
    assert t["changes"]["30"]["then"] == 100 and t["changes"]["30"]["pct"] == pytest.approx(-0.10)
    assert t["qty_month"] == pytest.approx(3000)                  # 30 days x 10 units of 10 g = 3,000 g
    assert t["changes"]["30"]["gp_effect_month"] == pytest.approx(3000)   # 300 units x 10 cheaper
    assert t["changes"]["365"] is None                            # the series is only 60 days long
    assert t["share_of_cogs"] == pytest.approx(1.0)
    assert t["gp_per_1pct"] == pytest.approx(-300 * 90 * 0.01)
    assert t["why"]["gp_effect"] and t["why"]["price_now"]


def test_daily_swing_parts_add_up_and_the_price_part_is_right(tmp_path):
    b = ic.Book.load(make_brand(tmp_path / "b", spend=100.0))
    sw = ic.daily_gp_swing(b, 30)
    assert "28 days" in sw["method"]
    for r in sw["days"]:
        assert r["sales"] + r["ad_spend"] + r["input_price"] == pytest.approx(r["change"], abs=2)
    first = sw["days"][0]                                         # the first day at the lower price
    assert first["date"] == "2026-10-29"
    assert first["input_price"] == pytest.approx(100)             # -10 units x (90 - 100)
    assert first["sales"] == pytest.approx(0) and first["ad_spend"] == pytest.approx(0)
    dod = ic.daily_gp_swing(b, 30, base="dod")
    assert dod["days"][0]["input_price"] == pytest.approx(100) and dod["days"][1]["input_price"] == pytest.approx(0)


def test_signal_scale_when_costs_fall_and_roas_holds(tmp_path):
    b = ic.Book.load(make_brand(tmp_path / "b"))
    s = ic.media_buyer_signal(b)
    assert s["state"] == "scale" and s["automatic"] is False and s["proposal_only"] is True
    # no brand break-even: base = sales / GP over 30 days = 1500 / 600 = 2.5; at the old price GP is 500 -> 3.0
    assert s["breakeven_now"] == pytest.approx(2.5) and s["breakeven_then"] == pytest.approx(3.0)
    assert "Proposal" in s["text"] and "changes nothing on its own" in s["text"]


def test_signal_tighten_when_costs_rise(tmp_path):
    b = ic.Book.load(make_brand(tmp_path / "b", old=90.0, new=100.0))
    s = ic.media_buyer_signal(b)
    assert s["state"] == "tighten"
    assert s["breakeven_now"] > s["breakeven_then"]
    assert "tighten" in s["text"]


def test_signal_holds_when_roas_is_under_the_new_breakeven(tmp_path):
    b = ic.Book.load(make_brand(tmp_path / "b", value=200.0))      # ROAS 2.0 < break-even 2.5
    s = ic.media_buyer_signal(b)
    assert s["state"] == "hold" and "keep the account budget" in s["text"]


def test_exposure_and_hedge_cover(tmp_path):
    root = make_brand(tmp_path / "b")
    e = ic.exposure(ic.Book.load(root))[0]
    w30 = e["windows"][0]
    assert e["per_day"] == pytest.approx(100) and w30["need"] == pytest.approx(3000) and w30["covered"] == 0
    assert w30["moves"]["+5"]["unhedged"] == pytest.approx(-300 * 90 * 0.05)
    ic.record_hedge(root, {"input": "gold", "kind": "supplier_contract", "quantity": 1500, "locked_rate": 85,
                           "start": "2026-11-28", "end": "2026-12-27"})
    e = ic.exposure(ic.Book.load(root))[0]
    w30, w90 = e["windows"][0], e["windows"][2]
    assert w30["covered"] == pytest.approx(1500) and w30["open"] == pytest.approx(1500)
    assert w30["moves"]["+5"]["hedged"] == pytest.approx(-150 * 90 * 0.05)
    assert w90["covered"] == pytest.approx(1500)


def test_record_hedge_validates_and_keeps_a_backup(tmp_path):
    root = make_brand(tmp_path / "b")
    good = {"input": "gold", "kind": "buy_ahead", "quantity": 100, "locked_rate": 88, "start": "2026-12-01", "end": "2026-12-31"}
    for bad in ({**good, "input": "copper"}, {**good, "quantity": -1}, {**good, "end": "2026-11-01"}, {**good, "kind": "swap"},
                {**good, "start": "tomorrow"}):
        with pytest.raises(ValueError):
            ic.record_hedge(root, bad)
    assert not (root / "inputs" / "hedges.yaml").exists()
    r1 = ic.record_hedge(root, good, by="owner@example.com")
    assert r1["saved"] and r1["backup"] is None and r1["hedge"]["qty_unit"] == "g"
    r2 = ic.record_hedge(root, {**good, "quantity": 50})
    assert r2["backup"] == "inputs/hedges.yaml.bak"
    assert len(ic.hedges(root)) == 2 and r1["hedge"]["id"] != r2["hedge"]["id"]
    assert len(yaml.safe_load((root / "inputs" / "hedges.yaml.bak").read_text(encoding="utf-8"))["hedges"]) == 1


def test_hedged_vs_unhedged_lines(tmp_path):
    root = make_brand(tmp_path / "b")
    assert ic.hedged_vs_unhedged(ic.Book.load(root))["has_hedge"] is False
    # 1,000 g over the last 10 days = 10 units a day, exactly what each day uses, locked at 80 vs market 90
    ic.record_hedge(root, {"input": "gold", "kind": "futures", "quantity": 1000, "locked_rate": 80,
                           "start": "2026-11-18", "end": "2026-11-27"})
    hv = ic.hedged_vs_unhedged(ic.Book.load(root))
    assert hv["has_hedge"] and len(hv["days"]) == 60
    assert hv["total_hedged"] - hv["total_unhedged"] == pytest.approx(1000)
    assert hv["hedges"][0]["gp_effect"] == pytest.approx(1000) and hv["hedges"][0]["status"] == "on"
    day = next(r for r in hv["days"] if r["date"] == "2026-11-27")
    assert day["hedged"] - day["unhedged"] == pytest.approx(100)


def test_fixed_share_input_is_a_replacement_cost_not_in_the_split(tmp_path):
    mats = [{"name": "Gold", "key": "gold", "series": "gold_inr_10g", "unit": "10 g", "qty_unit": "g", "qty_per_price_unit": 10, "share": "rules"},
            {"name": "Silver", "key": "silver", "series": "silver_inr_kg", "unit": "kg", "share": 0.1}]
    b = ic.Book.load(make_brand(tmp_path / "b", materials=mats))
    assert b.booked == {"gold": True, "silver": False}
    silver = next(t for t in ic.trends(b) if t["key"] == "silver")
    assert silver["share_of_cogs"] == pytest.approx(0.1)
    sw = ic.daily_gp_swing(b, 30)
    assert sw["replacement_only"] == ["Silver"] and sw["days"][0]["input_price"] == pytest.approx(100)


def test_owner_rate_wins(tmp_path):
    mats = [{"name": "Gold", "key": "gold", "series": "gold_inr_10g", "unit": "10 g", "qty_unit": "g", "qty_per_price_unit": 10,
             "share": "rules", "source": {"owner_rate": {"value": 95, "as_of": "2026-11-27"}}}]
    t = ic.trends(ic.Book.load(make_brand(tmp_path / "b", materials=mats)))[0]
    assert t["price_now"] == 95 and t["price_source"] == "owner's rate"
    assert t["changes"]["30"]["pct"] == pytest.approx(-0.05)


def test_refresh_prices_falls_back_and_flags(tmp_path):
    root = make_brand(tmp_path / "b")
    mats = yaml.safe_load((root / "inputs" / "input_materials.yaml").read_text(encoding="utf-8"))
    mats["inputs"].append({"name": "Cotton", "key": "cotton", "series": "cotton_inr_kg", "unit": "kg", "share": 0.3,
                           "source": {"primary": {"symbol": "CT=F"}, "fallback": {"symbol": "BAL"}}})
    (root / "inputs" / "input_materials.yaml").write_text(yaml.safe_dump(mats), encoding="utf-8")

    def fetch(symbol, start):
        if symbol == "CT=F":
            raise OSError("feed down")
        return pd.Series([150.0, 160.0], index=pd.to_datetime(["2026-11-26", "2026-11-27"]))

    rep = ic.refresh_prices(root, fetch=fetch)
    assert rep["cotton"]["ok"] and rep["cotton"]["source"] == "fallback" and rep["cotton"]["errors"]
    assert "gold" not in rep                                         # gold comes from the cost index series
    s, src = ic.price_series(root, next(m for m in ic.materials(root) if m["key"] == "cotton"))
    assert src.startswith("inputs/input_prices.csv") and s.iloc[-1] == 160


def test_inputs_payload_and_unconfigured_brand(tmp_path):
    d = ic.inputs(make_brand(tmp_path / "b"))
    assert d["configured"] and d["as_of"] == "2026-11-27"
    assert {"trends", "swing", "signal", "exposure", "hedged_vs_unhedged", "options", "disclaimer"} <= set(d)
    assert "not financial advice" in d["disclaimer"]
    assert [o["id"] for o in d["options"]] == ["buy_ahead", "supplier_contract", "metal_loan", "futures"]
    for o in d["options"]:
        assert o["cost"] and o["cover"] and o["not_protected"] and o["risks"]
    empty = tmp_path / "empty"
    (empty / "inputs").mkdir(parents=True)
    e = ic.inputs(empty)
    assert e["configured"] is False and e["options"] and "input_materials.yaml" in e["setup"]


def test_template_parses():
    tpl = Path(__file__).resolve().parents[2] / "agents" / "d2c-meta-media-buyer" / "templates" / "input_materials.yaml"
    cfg = yaml.safe_load(tpl.read_text(encoding="utf-8"))
    assert [m["key"] for m in cfg["inputs"]] == ["gold", "silver"]
    text = tpl.read_text(encoding="utf-8")
    for word in ("Cotton", "Milk", "Sugar", "crude"):
        assert word in text
