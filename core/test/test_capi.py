"""Phase 6: profit events for Meta. The Python reference maths must equal the worker's JavaScript (shared fixtures);
the config is built from a brand's own files; unconfirmed orders send nothing; Purchase is never touched.

Regenerate the shared expected results after a deliberate change to the maths:  AIB_REGEN_CAPI=1 pytest core/test/test_capi.py
"""

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

import core.capi as capi

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "workers/profit-capi-worker"
F = WORKER / "test/fixtures"
CFG = json.loads((F / "config.json").read_text(encoding="utf-8"))
ORDERS = json.loads((F / "orders.json").read_text(encoding="utf-8"))
NOW = datetime.fromisoformat("2026-11-25T12:00:00+05:30").timestamp()


def _expected():
    out = {o["order_id"]: capi.build_events(o, CFG, NOW) for o in ORDERS}
    out["1003_no_margins"] = capi.build_events(ORDERS[2], {**CFG, "category_margins": [], "default_margin": None}, NOW)
    return {"now": NOW, "results": json.loads(json.dumps(out))}


def test_python_matches_the_shared_expected_results():
    exp = _expected()
    if os.environ.get("AIB_REGEN_CAPI"):
        (F / "expected.json").write_text(json.dumps(exp, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert exp == json.loads((F / "expected.json").read_text(encoding="utf-8"))


def test_profit_build_up_by_hand():
    p = capi.order_profit(ORDERS[0], CFG)
    # 25,750 incl 3% tax -> 25,000 net; SKU cost 18,000; ship+pack 270; gateway 2% of 25,750 = 515;
    # expected returns 6.37% x (7,000 + 350 pickup) = 468.195
    assert p["product_gp"] == 7000.0 and p["gateway_fee"] == 515.0 and p["expected_returns"] == pytest.approx(468.2, abs=0.01)
    assert p["gross_profit"] == pytest.approx(25000 - 18000 - 270 - 515 - 468.195, abs=0.01) and p["margin_tier"] == "POAS_EXACT"
    cod = capi.order_profit(ORDERS[1], CFG)
    assert cod["gateway_fee"] == 0 and cod["expected_rto"] == 140.0 and cod["margin_tier"] == "POAS_ESTIMATED"
    assert [ln["basis"] for ln in cod["lines"]] == ["margin Gold/Chain", "sku_cost"]


def test_events_skip_old_unenabled_and_costless_orders_and_never_send_purchase():
    r = {o["order_id"]: capi.build_events(o, CFG, NOW) for o in ORDERS}
    assert [e["event_name"] for e in r["1001"]["events"]] == ["AIB_GrossProfit", "AIB_GrossProfit_NewCustomer"]
    assert r["1001"]["events"][0]["event_id"] == "aib_gp_1001" and r["1001"]["events"][1]["event_id"] == "aib_gpnc_1001"
    assert r["1004"]["events"][0]["action_source"] == "phone_call"          # brand turned phone orders on
    assert r["1005"]["skipped"] == "source_not_enabled" and r["1006"]["skipped"] == "older_than_7_days"
    assert r["1007"]["events"][0]["custom_data"]["value"] == 0 and r["1007"]["profit"]["gross_profit"] < 0
    bare = capi.build_events(ORDERS[2], {**CFG, "category_margins": [], "default_margin": None}, NOW)
    assert bare["skipped"] == "no_cost_data" and bare["events"] == []
    assert all(e["event_name"] != "Purchase" for x in r.values() for e in x["events"])
    u = r["1001"]["events"][0]["user_data"]
    assert u["em"] == [capi.sha("asha@example.com")] and u["ph"] == [capi.sha("919876543210")]
    assert u["client_ip_address"] == "203.0.113.5"


def _brand(tmp_path):
    b = tmp_path / "brand"
    (b / "inputs").mkdir(parents=True)
    (b / "brand_brain.json").write_text(json.dumps({"identity": {"currency": "INR", "market": "india_prepaid"},
                                                    "economics": {"category_margins_pct": {"Gold/Chain": 17.0, "*/*": 19.0, "default": 19.0}}}))
    (b / "inputs/cost_assumptions.csv").write_text("key,value\ntax_pct_included_in_price,3\nshipping_per_order,250\n"
                                                    "gateway_fee_pct_prepaid,2\nrto_rate_of_cod_pct,20\nrto_cost_per_rto_order,700\n")
    pd.DataFrame([{"sku": "a-1", "unit_cogs": 1000}, {"sku": "B-2", "unit_cogs": 0}]).to_csv(b / "inputs/sku_cogs.csv", index=False)
    pd.DataFrame([{"month": "2026-10", "sales": 100000, "refunds": 7000}, {"month": "2026-11", "sales": 100000, "refunds": 3000}]
                 ).to_csv(b / "inputs/store_monthly.csv", index=False)
    rows = []
    for i, (m, st, price) in enumerate([("2026-10-05", "completed", 80000), ("2026-10-06", "pending", 20000),
                                        ("2026-11-05", "completed", 100000)]):
        rows.append({"order_id": f"o{i}", "line_id": 1, "customer_id": f"c{i % 2}", "order_ts": m, "sku": "A-1",
                     "product_name": "x", "product_group": "Gold", "product_type": "Chain", "quantity": 1, "price": price,
                     "discount": 0, "payment_mode": "unknown", "status": st, "returned": False, "refund": 0})
    pd.DataFrame(rows).to_csv(b / "inputs/order_lines.csv", index=False)
    return b


def test_config_comes_from_the_brand_files_and_refunds_are_over_confirmed_sales(tmp_path):
    c = capi.build_config(_brand(tmp_path))
    assert c["sku_costs"] == {"A-1": 1000.0}                                  # zero costs dropped, SKUs upper-cased
    assert c["tax_pct"] == 0.03 and c["shipping"] == 250 and c["gateway_pct"] == 0.02 and c["default_country_code"] == "91"
    assert ["Gold", "Chain", 0.17] in c["category_margins"] and c["default_margin"] == 0.19
    assert c["return_rate"] == 0.0556                                         # 10,000 refunds / 180,000 confirmed (pending left out)
    assert c["action_sources"] == ["website"]


def test_dry_run_orders_leave_out_unconfirmed(tmp_path):
    b = _brand(tmp_path)
    ids = {o["order_id"] for o in capi.orders_from_lines(b, days=60)}
    assert ids == {"o0", "o2"}


def test_worker_tests_pass():
    r = subprocess.run(["node", "--test", "test/parity.test.mjs", "test/worker.test.mjs"], cwd=WORKER, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
