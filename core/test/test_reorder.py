"""Stock & reorder (core/engine/reorder.py, core/console/reorder_routes.py), on made-up brands in tmp folders.
Every order, cost and setting below is invented for the test. No network, no real brand data."""

from __future__ import annotations

import json
import math
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
import yaml

from core.engine import reorder as ro

END = date(2026, 11, 27)          # last day of orders
TODAY = date(2026, 11, 28)
ROOT = Path(__file__).resolve().parents[2]
EM = chr(0x2014)   # the em dash, built so this file does not contain one
MINE = [ROOT / "core" / "engine" / "reorder.py", ROOT / "core" / "console" / "reorder_routes.py", Path(__file__)]


# ------------------------------------------------------------------ builders

def lines_csv(root: Path, series: dict[str, tuple[str, str, list[float]]], end: date = END, price: float = 1000.0):
    """series: sku -> (product name, product type, units per day oldest first, ending on `end`)."""
    rows, n = [], 0
    for sku, (name, ptype, ys) in series.items():
        for i, q in enumerate(ys):
            if q:
                d = end - timedelta(days=len(ys) - 1 - i)
                n += 1
                rows.append({"order_id": f"o{n}", "line_id": 1, "order_ts": f"{d} 10:00:00", "sku": sku, "product_name": name,
                             "product_group": "Home", "product_type": ptype, "quantity": q, "price": price * q,
                             "status": "delivered", "returned": "false"})
    inp = root / "inputs"
    inp.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(inp / "order_lines.csv", index=False)


def stock_csv(root: Path, rows: list[dict]):
    (root / "inputs").mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(root / "inputs" / "stock.csv", index=False)
    (root / "connections.yaml").write_text("stock:\n  route: csv\n", encoding="utf-8")


def costs_csv(root: Path, costs: dict[str, float]):
    pd.DataFrame({"sku": list(costs), "unit_cogs": list(costs.values()), "valid_from": "2026-01-01"}).to_csv(
        root / "inputs" / "sku_cogs.csv", index=False)


def founder_yaml(root: Path, **over):
    s = {"founder_mode": True, "currency": "INR", "start_date": "2026-08-01",
         "gst": {"rate": 0.18, "prices_include_gst": True, "registered": True, "input_credit_on": ["cogs"]},
         "returns": {"rto_product_recovered": True}, "inventory": {"purchases": [], "amounts_include_gst": False}}
    s.update(over)
    (root / "founder.yaml").write_text(yaml.safe_dump(s), encoding="utf-8")


def flat_brand(tmp_path: Path, rate: float = 2, on_hand: float = 100, lead: int | None = 10, days: int = 84, **stock_extra) -> Path:
    root = tmp_path / "b"
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", [rate] * days)})
    row = {"sku": "A1", "on_hand": on_hand, **stock_extra}
    if lead:
        row["lead_time_days"] = lead
    stock_csv(root, [row])
    costs_csv(root, {"A1": 100})
    founder_yaml(root)
    return root


def item(p: dict, key: str) -> dict:
    return next(x for x in p["items"] if x["key"] == key)


# ------------------------------------------------------------------ the forecast on synthetic series

def test_flat_series_gives_a_flat_confident_forecast():
    f = ro.forecast_series([5.0] * 84, END)
    assert f.level == pytest.approx(5, abs=1e-6) and f.slope == pytest.approx(0, abs=1e-9)
    assert f.at(30) == pytest.approx(5, abs=1e-6)
    assert f.info["confidence"] == "high" and f.info["arrow"] == "flat" and "steady" in f.info["reason"]


def test_rising_series_catches_the_trend_and_plans_for_more():
    y = [2 + 0.05 * t for t in range(84)]
    f = ro.forecast_series(y, END)
    assert f.info["slope_raw"] == pytest.approx(0.05, abs=1e-3)
    assert not f.info["trend_capped"]
    assert f.level == pytest.approx(y[-1], rel=0.05)         # the level is brought up to today, not the 2-month average
    assert f.at(14) > f.level > sum(y[-28:]) / 28
    assert f.info["arrow"] == "up" and f.info["trend_pct"] > 0.1 and "Sales up" in f.info["reason"]


def test_falling_series_plans_for_less_and_never_below_zero():
    y = [8 - 0.06 * t for t in range(84)]
    f = ro.forecast_series(y, END)
    assert f.slope < 0 and f.at(14) < f.level
    assert f.info["arrow"] == "down" and "Sales down" in f.info["reason"]
    assert min(f.at(h) for h in range(1, 400)) >= 0


def test_weekday_pattern_is_caught_with_eight_weeks():
    days = [END - timedelta(days=83 - i) for i in range(84)]
    y = [9.0 if d.weekday() >= 5 else 3.0 for d in days]
    f = ro.forecast_series(y, END)
    idx = f.info["weekday_index"]
    assert f.info["weekday_pattern"] and idx[5] > 1.4 and idx[0] < 0.9
    sat = next(h for h in range(1, 8) if (END + timedelta(days=h)).weekday() == 5)
    mon = next(h for h in range(1, 8) if (END + timedelta(days=h)).weekday() == 0)
    assert f.at(sat) > 2 * f.at(mon)
    assert "Busier on Sat and Sun" in f.info["reason"]
    short = ro.forecast_series(y[-35:], END)                # under 8 weeks: no weekday pattern
    assert not short.info["weekday_pattern"]


def test_sold_out_days_are_left_out_not_counted_as_zero():
    y = [4.0] * 84
    gaps = [None if 30 <= i < 50 or i >= 77 else v for i, v in enumerate(y)]
    zeros = [0.0 if v is None else v for v in gaps]
    f_gap, f_zero = ro.forecast_series(gaps, END), ro.forecast_series(zeros, END)
    assert f_gap.level == pytest.approx(4, abs=1e-6)
    assert f_zero.level < 3.5
    assert f_gap.info["missing_days"] == 27 and "27 sold-out days left out" in f_gap.info["reason"]


def test_damping_and_the_cap_stop_runaway_growth():
    y = [1.05 ** t for t in range(84)]
    f = ro.forecast_series(y, END, cap=0.3)
    assert f.info["trend_capped"] and abs(f.slope) <= 0.3 * f.info["level_windows"] / 30 + 1e-9
    ceiling = f.level + f.slope * ro.DAMP_SUM
    assert f.at(365) <= ceiling * max(f.dow) + 1e-6
    assert f.at(364) == pytest.approx(f.at(357), rel=0.01)   # it levels off (same weekday a week apart)
    assert max(f.dow) - min(f.dow) < 0.05                   # steady growth is not read as a weekday pattern
    assert f.at(365) < 2 * f.level                            # never runs away
    assert "capped at 30% a month" in f.info["reason"]


def test_backtest_runs_and_reports_the_error():
    bt = ro.backtest([5.0] * 84, END)
    assert bt["days"] == 14 and bt["actual"] == 70 and bt["error_pct"] == pytest.approx(0, abs=1e-6)
    y = [5.0] * 70 + [10.0] * 14
    bt2 = ro.backtest(y, END)
    assert bt2["error_pct"] == pytest.approx(0.5, abs=0.02) and bt2["bias_pct"] < 0 and len(bt2["daily_forecast"]) == 14
    assert ro.backtest([5.0] * 30, END) is None               # too short to test


def test_new_item_is_low_confidence_and_mixes_in_its_category():
    f = ro.forecast_series([1.0] * 7, END, category_rate=5.0, new_days=14)
    assert f.info["new"] and f.info["confidence"] == "low" and f.info["category_used"]
    assert f.level == pytest.approx(0.5 * 1 + 0.5 * 5)
    assert f.slope == 0 and "New: only 7 days" in f.info["reason"]


def test_round_qty_to_moq_and_case_pack():
    assert ro.round_qty(0, 50, 12) == 0
    assert ro.round_qty(-3, 50, 12) == 0
    assert ro.round_qty(7.2, 0, 1) == 8
    assert ro.round_qty(7.2, 50, 1) == 50
    assert ro.round_qty(51, 50, 12) == 60
    assert ro.round_qty(13, 0, 12) == 24


# ------------------------------------------------------------------ the plan on a made-up brand

def test_order_by_and_quantity_follow_the_formulas(tmp_path):
    root = flat_brand(tmp_path, rate=2, on_hand=100, lead=10)
    ro.save_settings(root, {"target_cover_days": 45, "default_case_pack": 12})
    p = ro.plan(root, today=TODAY, cash=None)
    a = item(p, "A1")
    assert a["rate_per_day"] == pytest.approx(2, abs=1e-6)
    assert a["safety_stock"] == pytest.approx(0, abs=1e-6)     # a perfectly flat history does not swing
    assert a["cover_days"] == pytest.approx(50, abs=0.01)
    assert a["runs_out"] == str(TODAY + timedelta(days=50))
    assert a["order_by"] == str(TODAY + timedelta(days=40))     # runs out - lead time
    assert a["status"] == "fine" and a["qty_raw"] == pytest.approx(90, abs=0.01)   # 45 days x 2 at the order-by day
    assert a["qty"] == 96                                      # up to whole cases of 12
    assert a["cost"] == 9600 and a["gst"] == pytest.approx(1728) and a["cash"] == pytest.approx(11328)
    assert a["lands_if_today"] == str(TODAY + timedelta(days=10)) and a["lead_basis"] == "fact"
    assert a["confidence"] == "high" and a["backtest"]["error_pct"] == pytest.approx(0, abs=1e-6)
    assert p["accuracy"]["items"] == 1 and "off by 0%" in p["accuracy"]["say"]


def test_status_windows_and_safety_stock_from_the_swing(tmp_path):
    root = tmp_path / "b"
    noisy = [(3 if i % 2 else 1) for i in range(84)]          # 2 a day on average, swinging
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", noisy), "B1": ("Beta Pack", "Packs", [2] * 84)})
    stock_csv(root, [{"sku": "A1", "on_hand": 30, "lead_time_days": 10}, {"sku": "B1", "on_hand": 0, "lead_time_days": 10}])
    costs_csv(root, {"A1": 50, "B1": 50})
    founder_yaml(root)
    p = ro.plan(root, today=TODAY, cash=None)
    a, b = item(p, "A1"), item(p, "B1")
    z = ro._z(0.95)
    assert a["safety_stock"] > 0 and "95% service level" in a["safety_basis"]
    sigma = (a["safety_stock"] / z) / math.sqrt(10)
    assert sigma == pytest.approx(1.0, abs=0.05)              # daily sales swing by 1 around 2
    assert a["status"] == "order_now"                         # 30 units cover 15 days, lead 10 + safety stock
    assert b["status"] == "sold_out" and b["qty"] > 0 and b["missing_days"] == 0
    assert p["counts"]["order_now_total"] == 2


def test_a_sale_period_raises_the_forecast_and_brings_the_order_forward(tmp_path):
    root = flat_brand(tmp_path, rate=2, on_hand=100, lead=10)
    base = item(ro.plan(root, today=TODAY, cash=None), "A1")
    ro.save_settings(root, {"bumps": [{"name": "Winter sale", "start": str(TODAY + timedelta(days=5)),
                                       "end": str(TODAY + timedelta(days=14)), "multiplier": 3}]})
    p = ro.plan(root, today=TODAY, cash=None)
    bumped = item(p, "A1")
    assert bumped["rate_per_day"] > base["rate_per_day"]
    assert bumped["cover_days"] == pytest.approx(30, abs=0.01)  # 5 days x 2 + 10 days x 6 = 70 by day 15, then 30 more at 2 a day
    assert bumped["order_by"] < base["order_by"]
    assert any(e["name"] == "Winter sale" and e["multiplier"] == 3 for e in p["events"])
    assert bumped["chart"]["ahead"][6] == pytest.approx(6, abs=1e-6)


def test_calendar_events_without_a_multiplier_are_listed_not_planned(tmp_path):
    root = flat_brand(tmp_path)
    pd.DataFrame([{"event_name": "Festival week", "start_date": str(TODAY + timedelta(days=20)),
                   "end_date": str(TODAY + timedelta(days=25)), "status": "draft"}]).to_csv(
        root / "inputs" / "sales_calendar.csv", index=False)
    p = ro.plan(root, today=TODAY, cash=None)
    ev = next(e for e in p["events"] if e["name"] == "Festival week")
    assert ev["multiplier"] is None and "not plan for it" in ev["say"]
    assert item(p, "A1")["rate_per_day"] == pytest.approx(2, abs=1e-6)


def test_stock_history_and_sold_out_now_leave_those_days_out(tmp_path):
    root = tmp_path / "b"
    ys = [4.0] * 60 + [0.0] * 24                             # sold out for the last 24 days
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", ys), "B1": ("Beta Pack", "Packs", [4.0] * 40 + [0.0] * 10 + [4.0] * 34)})
    stock_csv(root, [{"sku": "A1", "on_hand": 0, "lead_time_days": 7}, {"sku": "B1", "on_hand": 500, "lead_time_days": 7}])
    pd.DataFrame([{"date": str(END - timedelta(days=43 - i)), "sku": "B1", "on_hand": 0} for i in range(10)]).to_csv(
        root / "inputs" / "stock_history.csv", index=False)
    costs_csv(root, {"A1": 10, "B1": 10})
    p = ro.plan(root, today=TODAY, cash=None)
    a, b = item(p, "A1"), item(p, "B1")
    assert a["missing_days"] == 24 and a["rate_per_day"] == pytest.approx(4, abs=0.01)
    assert a["status"] == "sold_out" and a["qty"] > 0
    assert b["missing_days"] == 10 and b["rate_per_day"] == pytest.approx(4, abs=0.01)


def test_parts_from_the_bill_of_materials_are_exploded_and_estimated(tmp_path):
    root = tmp_path / "b"
    lines_csv(root, {"K1": ("Starter Kit", "Kit", [2] * 60), "P1": ("Strap Pair", "Parts", [1] * 60)})
    inp = root / "inputs"
    pd.DataFrame([{"component": "strap", "unit": "piece", "unit_cost": 5, "pieces_per_kit": 10},
                  {"component": "box", "unit": "piece", "unit_cost": 20, "pieces_per_kit": 1}]).to_csv(inp / "bom.csv", index=False)
    pd.DataFrame([{"product_match": "Starter Kit", "component": "strap", "qty_per_unit": 10},
                  {"product_match": "Starter Kit", "component": "box", "qty_per_unit": 1},
                  {"product_match": "Strap Pair", "component": "strap", "qty_per_unit": 2}]).to_csv(inp / "sku_recipe.csv", index=False)
    founder_yaml(root, inventory={"amounts_include_gst": False, "purchases": [
        {"date": str(END - timedelta(days=70)), "item": "first kits", "amount": 1, "units_kits": 200},
        {"date": str(TODAY + timedelta(days=5)), "item": "next kits", "amount": 1, "units_kits": 50}]})
    p = ro.plan(root, today=TODAY, cash=None)
    assert p["configured"] and p["stock_source"]["kind"] == "estimate"
    strap, box = item(p, "STRAP"), item(p, "BOX")
    assert strap["kind"] == "part" and strap["on_hand"] == pytest.approx(200 * 10 - 60 * (2 * 10 + 2))   # 680
    assert box["on_hand"] == pytest.approx(200 - 120)
    assert strap["rate_per_day"] == pytest.approx(22, abs=1e-6) and box["rate_per_day"] == pytest.approx(2, abs=1e-6)
    assert strap["incoming"] == 500 and strap["incoming_parts"][0]["what"].startswith("stock purchase")
    assert strap["on_hand_basis"].startswith("estimate")
    c = p["components"]
    assert c["kits_can_make"] == 68 and c["limited_by"] == "strap"
    assert strap["kits_equivalent"] == pytest.approx(strap["qty"] / 10, abs=0.05)
    assert strap["unit_cost"] == 5 and strap["cost_basis"].startswith("inputs/bom.csv")
    assert any(r["key"] == "STRAP" for r in p["production"]["rows"])


def test_no_stock_and_no_purchase_units_gives_a_clear_empty_state(tmp_path):
    root = tmp_path / "b"
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", [1] * 20)})
    p = ro.plan(root, today=TODAY, cash=None)
    assert p["configured"] is False and p["empty"]["link"] == "#sources/add/stock"
    assert any("inputs/stock.csv" in x for x in p["empty"]["how"])


def test_places_show_cover_and_suggest_a_transfer(tmp_path):
    root = tmp_path / "b"
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", [4] * 84)})
    stock_csv(root, [{"sku": "A1", "warehouse": "North", "on_hand": 6, "lead_time_days": 7},
                     {"sku": "A1", "warehouse": "South", "on_hand": 300, "lead_time_days": 7}])
    costs_csv(root, {"A1": 10})
    p = ro.plan(root, today=TODAY, cash=None)
    L = p["locations"]
    assert L["names"] == ["North", "South"] and "equal share" in L["shares_note"]
    north = next(r for r in L["rows"] if r["location"] == "North")
    assert north["low"] and north["cover_days"] == pytest.approx(3, abs=0.01) and north["share_basis"].startswith("equal")
    t = L["transfers"][0]
    assert (t["from"], t["to"]) == ("South", "North") and t["qty"] == 147   # both last 76.5 days after
    assert t["to_cover_after"] == pytest.approx(t["from_cover_after"], abs=0.6)
    assert item(p, "A1")["on_hand"] == 306
    ro.save_settings(root, {"location_shares": {"North": 0.75, "South": 0.25}})
    L2 = ro.plan(root, today=TODAY, cash=None)["locations"]
    assert next(r for r in L2["rows"] if r["location"] == "North")["share"] == 0.75


def test_cash_check_ranks_orders_when_cash_is_short(tmp_path):
    root = tmp_path / "b"
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", [2] * 84), "B1": ("Beta Pack", "Packs", [2] * 84),
                     "C1": ("Gamma Pack", "Packs", [2] * 84)})
    stock_csv(root, [{"sku": "A1", "on_hand": 4, "lead_time_days": 10},    # sells out before new stock could land
                     {"sku": "B1", "on_hand": 6, "lead_time_days": 10},    # same, and earns more per unit
                     {"sku": "C1", "on_hand": 30, "lead_time_days": 10}])  # order soon-ish, lasts 15 days
    costs_csv(root, {"A1": 100, "B1": 100, "C1": 100})
    founder_yaml(root)
    ro.save_settings(root, {"items": {"B1": {"unit_cost": 50}}})
    p = ro.plan(root, today=TODAY, cash={"balance": 7000, "basis": "estimate", "source": "test"})
    c = p["cash"]
    assert c["short"] and c["gap"] > 0 and c["balance"] == 7000
    order = [r["key"] for r in c["priority"]]
    assert order[:2] == ["B1", "A1"] and order[-1] == "C1"     # urgent first, more margin first
    assert c["priority"][0]["fits"] is True and c["priority"][-1]["fits"] is False
    assert "Cash is short" in p["takeaway"]
    unknown = ro.plan(root, today=TODAY, cash=None)["cash"]
    assert unknown["balance"] is None and unknown["say"].startswith("Cash on hand is not known")


def test_slow_and_dead_stock_show_the_cash_tied_up(tmp_path):
    root = tmp_path / "b"
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", [2] * 84), "D1": ("Old Pack", "Packs", [1] * 20 + [0] * 64)})
    stock_csv(root, [{"sku": "A1", "on_hand": 50, "lead_time_days": 5}, {"sku": "D1", "on_hand": 40, "lead_time_days": 5},
                     {"sku": "E1", "on_hand": 10}])
    costs_csv(root, {"A1": 10, "D1": 25, "E1": 3})
    p = ro.plan(root, today=TODAY, cash=None)
    d = item(p, "D1")
    assert d["status"] == "no_sales" and d["qty"] == 0 and "No sale in 30+ days" in d["reason"]
    dead = {x["key"]: x for x in p["dead_stock"]["items"]}
    assert dead["D1"]["value"] == 1000 and dead["E1"]["value"] == 30 and dead["E1"]["last_sold"] is None
    assert p["dead_stock"]["value"] == 1030 and "A1" not in dead


def test_settings_validate_and_merge(tmp_path):
    root = flat_brand(tmp_path)
    bad = [{"safety_days": -1}, {"service_level": 1.2}, {"target_cover_days": "lots"}, {"nonsense": 1},
           {"bumps": [{"name": "x", "start": "2026-12-10", "end": "2026-12-01", "multiplier": 2}]},
           {"bumps": [{"name": "x", "start": "2026-12-01", "end": "2026-12-02", "multiplier": 50}]},
           {"suppliers": {"Acme": {"lead_time_days": 0}}}, {"items": {"A1": {"colour": "red"}}},
           {"location_shares": {"North": 3}}, {"now_days": 20, "soon_days": 5}, {"max_trend_per_month": 2}]
    for b in bad:
        with pytest.raises(ValueError):
            ro.save_settings(root, b)
    ro.save_settings(root, {"service_level": 0.98, "suppliers": {"Acme": {"lead_time_days": 21, "moq": 100, "case_pack": 25}},
                            "items": {"a1": {"supplier": "Acme"}}})
    ro.save_settings(root, {"target_cover_days": 60})          # a partial save keeps the rest
    s = ro.load_settings(root)
    assert s["service_level"] == 0.98 and s["target_cover_days"] == 60 and s["items"]["A1"]["supplier"] == "Acme"
    assert (root / ro.SETTINGS_FILE).with_name("settings.json.bak").exists()
    lines_csv(root, {"A1": ("Alpha Pack", "Packs", [2] * 84)})
    stock_csv(root, [{"sku": "A1", "on_hand": 100}])           # no lead time in the file: the supplier's is used
    a = item(ro.plan(root, today=TODAY, cash=None), "A1")
    assert a["lead_time_days"] == 21 and a["lead_basis"] == "owner" and a["moq"] == 100 and a["case_pack"] == 25
    assert a["qty"] % 25 == 0 and a["qty"] >= 100


def test_lead_time_falls_back_to_a_stated_default(tmp_path):
    root = flat_brand(tmp_path, lead=None)
    p = ro.plan(root, today=TODAY, cash=None)
    a = item(p, "A1")
    assert a["lead_time_days"] == ro.STATED_LEAD_DAYS and a["lead_basis"] == "assumed"
    assert any("no lead time" in n for n in p["needs"])


def test_mark_as_ordered_counts_as_incoming_until_closed(tmp_path):
    root = flat_brand(tmp_path, rate=2, on_hand=100, lead=10)
    # the stock file is saved on TODAY, not on the real date: an order due after the file was saved counts as
    # incoming, so a real clock past the due date would quietly turn the order into "already in the file"
    t = datetime.combine(TODAY, datetime.min.time()).timestamp()
    os.utime(root / "inputs" / "stock.csv", (t, t))
    before = item(ro.plan(root, today=TODAY, cash=None), "A1")
    with pytest.raises(ValueError):
        ro.mark_ordered(root, {"item": "NOPE", "qty": 5}, today=TODAY)
    with pytest.raises(ValueError):
        ro.mark_ordered(root, {"item": "A1", "qty": 0}, today=TODAY)
    r = ro.mark_ordered(root, {"item": "a1", "qty": 60, "expected_date": str(TODAY + timedelta(days=20))}, by="owner@test", today=TODAY)
    assert r["saved"]["item"] == "A1" and r["saved"]["unit_cost"] == 100 and "No order was sent" in r["note"]
    p = ro.plan(root, today=TODAY, cash=None)
    after = item(p, "A1")
    assert after["incoming"] == 60 and after["position"] == 160
    assert after["cover_days"] == pytest.approx(80, abs=0.01) and after["order_by"] > before["order_by"]
    assert p["orders"][0]["counted"] is True
    ro.set_order_status(root, {"id": r["saved"]["id"], "status": "cancelled"}, by="owner@test")
    assert item(ro.plan(root, today=TODAY, cash=None), "A1")["incoming"] == 0
    with pytest.raises(ValueError):
        ro.set_order_status(root, {"id": "missing", "status": "received"})


def test_export_is_a_purchase_list(tmp_path):
    root = flat_brand(tmp_path, rate=2, on_hand=10, lead=10)
    data, ctype, name = ro.export_csv(root, today=TODAY)
    assert ctype == "text/csv" and name.startswith("purchase_list_")
    rows = data.decode().splitlines()
    assert rows[0].split(",")[:4] == ["supplier", "item", "name", "kind"] and len(rows) == 2 and ",A1," in rows[1]


def test_production_weeks_keep_stock_above_safety():
    cv = ro.Curve([10.0] * ro.HORIZON)
    weeks = ro.production_weeks(cv, on_hand=100, arrivals=[], ss=20, lead=14, target=28, moq=0, case=50, today=TODAY, weeks=8)
    assert len(weeks) == 8 and all(w["stock_end"] >= 20 for w in weeks)
    first = next(w for w in weeks if w["make"])
    assert first["make"] % 50 == 0 and first["start_by"] == str(date.fromisoformat(first["week"]) - timedelta(days=14))
    assert weeks[0]["make"] == 0 and weeks[1]["make"] > 0 and weeks[1]["late"]   # the second week lands inside the lead time


def test_plan_output_has_no_em_dashes(tmp_path):
    root = flat_brand(tmp_path)
    text = json.dumps(ro.plan(root, today=TODAY, cash=None), ensure_ascii=False)
    assert EM not in text
    assert EM not in json.dumps(ro._empty(), ensure_ascii=False)


# ------------------------------------------------------------------ routes

CTX = {"by": "owner@test", "nomoney": False}


def test_routes_are_registered_with_their_roles():
    from core.console import access, desk_routes
    assert "reorder_routes" in desk_routes.MODULES
    desk_routes.load()
    for path in ("desk/reorder/plan", "desk/reorder/export.csv"):
        assert path in desk_routes.GET and getattr(desk_routes.GET[path], "nocache", False)
    for path, role in (("desk/reorder/settings", "owner"), ("desk/reorder/mark_ordered", "editor"),
                       ("desk/reorder/order_status", "editor")):
        assert desk_routes.POST[path]["role"] == role and desk_routes.POST[path]["write"] is True
        assert access.needed(path, {}) == role


def test_routes_gate_on_founder_mode_and_money(tmp_path, monkeypatch):
    from core.console import desk_routes
    root = flat_brand(tmp_path)
    monkeypatch.setattr(ro, "_founder_cash", lambda r: {"balance": 50000.0, "basis": "estimate", "source": "test"})
    p = desk_routes.handle_get(root, "desk/reorder/plan", {}, CTX)
    assert p["enabled"] and p["configured"] and p["cash"]["balance"] == 50000
    hid = desk_routes.handle_get(root, "desk/reorder/plan", {}, {**CTX, "nomoney": True})
    assert hid["enabled"] is False
    out = desk_routes.handle_post(root, "desk/reorder/settings", {"target_cover_days": 60}, CTX)
    assert out["settings"]["target_cover_days"] == 60
    data = desk_routes.handle_get(root, "desk/reorder/export.csv", {}, CTX)
    assert isinstance(data, tuple) and data[1] == "text/csv"
    founder_yaml(root, founder_mode=False)
    off = desk_routes.handle_get(root, "desk/reorder/plan", {}, CTX)
    assert off["enabled"] is False and "Founder mode is off" in off["why"]
    with pytest.raises(ValueError):
        desk_routes.handle_post(root, "desk/reorder/settings", {"target_cover_days": 60}, CTX)


def test_screen_is_founder_only_and_sits_after_founder():
    ui = ROOT / "core" / "console" / "ui"
    lib = (ui / "lib.js").read_text(encoding="utf-8")
    assert "founder-stock" in lib
    from core.console import desk_routes
    desk_routes.load()
    assert "desk/reorder/plan" in desk_routes.GET and "desk/reorder/settings" in desk_routes.POST


# ------------------------------------------------------------------ house rules on my own files

def test_my_files_have_no_em_dashes_and_no_real_brand_names():
    clients = ROOT / "clients"
    names = set()
    if clients.is_dir():
        for d in clients.iterdir():
            if d.is_dir() and d.name not in ("example-brand",) and not d.name.startswith((".", "_", "brand-")):
                names.add(d.name.lower())
                names.update(w for w in d.name.lower().replace("_", "-").split("-") if len(w) >= 5)
    for f in MINE:
        text = f.read_text(encoding="utf-8")
        assert EM not in text, f.name
        low = text.lower()
        for n in names:
            assert n not in low, (f.name, "names a real brand")


def test_finished_kits_count_toward_their_parts_and_their_cash_is_not_counted_twice(tmp_path):
    root = tmp_path / "b"
    lines_csv(root, {"K1": ("Starter Kit", "Kit", [2] * 60), "P1": ("Strap Pair", "Parts", [1] * 60)})
    inp = root / "inputs"
    pd.DataFrame([{"component": "strap", "unit": "piece", "unit_cost": 5, "pieces_per_kit": 10},
                  {"component": "box", "unit": "piece", "unit_cost": 20, "pieces_per_kit": 1}]).to_csv(inp / "bom.csv", index=False)
    pd.DataFrame([{"product_match": "Starter Kit", "component": "strap", "qty_per_unit": 10},
                  {"product_match": "Starter Kit", "component": "box", "qty_per_unit": 1},
                  {"product_match": "Strap Pair", "component": "strap", "qty_per_unit": 2}]).to_csv(inp / "sku_recipe.csv", index=False)
    founder_yaml(root, inventory={"amounts_include_gst": False, "purchases": [
        {"date": str(END - timedelta(days=70)), "item": "first kits", "amount": 1, "units_kits": 200}]})
    stock_csv(root, [{"sku": "K1", "warehouse": "Main", "on_hand": 20, "lead_time_days": 7}])
    p = ro.plan(root, today=TODAY, cash=None)
    strap, box, kit = item(p, "STRAP"), item(p, "BOX"), item(p, "K1")
    built = [x for x in strap["incoming_parts"] if "already built into" in x["what"]]
    assert built and built[0]["qty"] == pytest.approx(20 * 10)
    assert any("already built into" in x["what"] and x["qty"] == pytest.approx(20) for x in box["incoming_parts"])
    assert kit["action"] == "make" and kit["cash_in_parts"] and "counted on those parts" in kit["cash_note"]
    counted = [x for x in p["items"] if x["qty"] > 0 and x["status"] in ("sold_out", "order_now", "order_soon")]
    assert p["cash_needed"]["total"] == pytest.approx(
        round(sum(float(x["cash"] or 0) for x in counted if not x.get("cash_in_parts"))), abs=1)
