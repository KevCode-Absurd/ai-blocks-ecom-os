"""Founder mode: landers (core.connect.founder_ingest) and the engine (core.engine.founder) on a small synthetic brand.
No real data: every order, charge and setting below is made up for the test."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
import yaml

from core.connect import founder_ingest as fi
from core.engine import founder as fe

END = "2026-11-30"
KIT = "Starter Safety Kit"
SET4 = "Corner Guards (Set of 4)"
OUTLET = "Outlet Covers (Pack of 12)"
KIT_COST = 5 * 12 + 74 * 2 + 35 + 40  # 283


def _money(v):
    return {"shopMoney": {"amount": str(v)}}


def sp_order(n, created, mode, lines, *, cancelled=False, owner_test=False, fin="PAID", ful="FULFILLED", tags=()):
    total = sum(q * p for _, q, p in lines)
    return {
        "name": f"#{n}", "createdAt": created, "cancelledAt": created if cancelled else None, "test": False,
        "displayFinancialStatus": fin, "displayFulfillmentStatus": ful,
        "paymentGatewayNames": ["Cash on Delivery (COD)"] if mode == "cod" else ["Cards, UPI by a gateway"],
        "taxesIncluded": True, "tags": list(tags), "discountCodes": [],
        "totalPriceSet": _money(total), "subtotalPriceSet": _money(total), "totalDiscountsSet": _money(0),
        "totalTaxSet": _money(0), "totalShippingPriceSet": _money(0), "totalRefundedSet": _money(0),
        "owner_test": owner_test, "province": "Karnataka", "zip": "560001",
        # personal data a raw pull might carry; it must never land
        "customer": {"firstName": "Jane", "lastName": "Doeface", "email": "jane@example.com"},
        "lineItems": {"nodes": [{"name": name, "sku": None, "quantity": q, "originalUnitPriceSet": _money(p),
                                 "discountedUnitPriceSet": _money(p), "totalDiscountSet": _money(0),
                                 "variant": {"id": f"gid://shopify/ProductVariant/{900 + i}", "product": {"title": name}}}
                                for i, (name, q, p) in enumerate(lines)]},
    }


def charges(fr="N/A", cod="N/A", applied="N/A", cwa="N/A", rto_c="N/A", rto_a="N/A", zone="z_d"):
    return {"zone": zone, "freight_charges": fr, "cod_charges": cod, "applied_weight_amount": applied,
            "charge_weight_amount": cwa, "charged_weight_amount_rto": rto_c, "applied_weight_amount_rto": rto_a,
            "applied_weight": "1.0", "charged_weight": ""}


def sr_pair(i, channel, status, mode, ch, *, awb=True, delivered=None, rto_done=None, created="2 Nov 2026, 10:00 AM"):
    o = {"sr_order_id": 5000 + i, "channel_order_id": channel, "shopify_order_id": None, "created_at": created,
         "status": status, "payment_method": mode, "total": "0", "customer_state": "Karnataka", "customer_pincode": "560001",
         "customer_name": "Jane Doeface", "zone": ch.get("zone", ""), "awb": f"AWB{i}" if awb else "",
         "courier": "Test Surface" if awb else "", "weight": "1.0", "pickup_date": created if awb else None,
         "shipped_date": "2026-11-03 10:00:00" if awb else None, "delivered_date": delivered,
         "rto_initiated_date": rto_done or "0000-00-00 00:00:00", "rto_delivered_date": rto_done or "0000-00-00 00:00:00",
         "owner_test": False}
    s = {"sr_shipment_id": 7000 + i, "sr_order_id": 5000 + i, "awb": f"AWB{i}" if awb else "", "status": status,
         "payment_method": mode, "created_at": "2nd Nov 2026 10:00 AM", "charges": ch}
    return o, s


DELIVERED_COD = charges(fr="300.00", cod="50", applied="300.00", rto_a="110.00")
RTO_COD = charges(fr="250.00", cod="50", applied="300.00", rto_c="120.00", rto_a="110.00")
DISPUTE_COD = charges(fr="300.00", cod="50", applied="300.00", cwa="400.00", rto_a="110.00")
PREPAID = charges(fr="200.00", applied="200.00", rto_a="90.00")


def settings(**over):
    s = {
        "founder_mode": True, "currency": "INR", "start_date": "2026-10-01",
        "gst": {"rate": 0.18, "prices_include_gst": True, "registered": True,
                "input_credit_on": ["ads", "cogs", "shipping", "gateway"],
                "show": {"ads": "before_gst", "cogs": "before_gst", "shipping": "after_gst", "gateway": "before_gst"},
                "shipping_rates_include_gst": False, "ads_gst_billed_on_top": True},
        "pricing": {"prepaid_discount_per_order": 299, "prepaid_discount_applies_to": "all_prepaid_orders"},
        "payment_gateway": {"fee_pct": 0.02, "fee_gst": 0.18},
        "exclude": {"order_names": ["#99"], "shopify_test_orders": True},
        "returns": {"lookback_days": 120, "min_finished_orders": 5, "fallback_rto_rate": {"cod": 0.12, "prepaid": 0.03},
                    "rto_product_recovered": True, "rto_restock_loss_pct": 0.0, "stale_unshipped_days": 21},
        "shipping_estimate": {"window_days": 14, "remote_state_uplift": {"states": ["Ladakh"], "uplift_pct": 0.15}},
        "cogs": {"source": "inputs/bom.csv", "recipes": "inputs/sku_recipe.csv", "part_order_packaging": 20},
        "opex_monthly": {"employees": 0, "software": 500},
        "one_off_costs": [{"date": "2026-10-05", "item": "samples", "amount": 300}],
        "marketing_other": [{"date": "2026-11-10", "channel": "influencer", "amount": 1000}],
        "capital": {"founder_equity_in": None, "loans": [{"name": "loan", "amount": 5000, "date": "2026-10-01"}],
                    "opening_cash": 0},
        "inventory": {"purchases": [{"date": "2026-10-01", "amount": 11800, "units_kits": 40}]},
        "income_tax": {"provision_rate": 0.0},
    }
    for k, v in over.items():
        s[k] = {**s[k], **v} if isinstance(s.get(k), dict) and isinstance(v, dict) else v
    return s


def make_brand(tmp_path: Path, **over) -> Path:
    root = tmp_path / "brand"
    (root / "inputs" / "source").mkdir(parents=True)
    (root / "meta").mkdir()
    (root / "founder.yaml").write_text(yaml.safe_dump(settings(**over)), encoding="utf-8")
    with (root / "inputs" / "bom.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["component", "unit", "unit_cost", "pieces_per_kit", "kit_line_cost", "valid_from", "source"])
        w.writerows([["corner_guard", "piece", 5, 12, 60, "", "t"], ["edge_strip", "strip", 74, 2, 148, "", "t"],
                     ["outlet_pack", "pack", 35, 1, 35, "", "t"], ["kit_box", "set", 40, 1, 40, "", "t"]])
    with (root / "inputs" / "sku_recipe.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["product_match", "component", "qty_per_unit", "note"])
        w.writerows([[KIT, "corner_guard", 12, ""], [KIT, "edge_strip", 2, ""], [KIT, "outlet_pack", 1, ""],
                     [KIT, "kit_box", 1, ""], [SET4, "corner_guard", 4, ""], [OUTLET, "outlet_pack", 1, ""],
                     ["Free Gift", "none", 0, ""]])
    kit = [(KIT, 1, 2799)]
    sp, sro, srs = [], [], []

    def add(n, created, mode, lines, sr=None, **kw):
        sp.append(sp_order(n, created, mode, lines, **kw))
        if sr:
            o, s = sr_pair(n, str(n), *sr[:3], **(sr[3] if len(sr) > 3 else {}))
            sro.append(o)
            srs.append(s)

    add(99, "2026-11-01T05:00:00Z", "cod", kit, cancelled=True, owner_test=True, fin="VOIDED")
    for n in range(2, 10):  # 8 delivered COD kits
        add(n, f"2026-11-{n:02d}T05:00:00Z", "cod", kit,
            sr=("DELIVERED", "cod", DISPUTE_COD if n == 2 else DELIVERED_COD, {"delivered": "2026-11-12 10:00:00"}))
    for n in (10, 11):  # 2 COD returns to origin
        add(n, f"2026-11-{n:02d}T05:00:00Z", "cod", kit, fin="PENDING",
            sr=("RTO DELIVERED", "cod", RTO_COD, {"rto_done": "2026-11-20 10:00:00"}))
    add(12, "2026-11-25T05:00:00Z", "cod", kit, fin="PENDING", sr=("IN TRANSIT", "cod", DELIVERED_COD))
    add(13, "2026-11-29T05:00:00Z", "cod", kit, fin="PENDING", ful="UNFULFILLED",
        sr=("NEW", "cod", charges(), {"awb": False}))
    add(14, "2026-11-14T05:00:00Z", "prepaid", kit, sr=("DELIVERED", "prepaid", PREPAID, {"delivered": "2026-11-18 10:00:00"}))
    add(15, "2026-11-15T05:00:00Z", "prepaid", [(SET4, 3, 199), (OUTLET, 1, 199), ("Free Gift", 1, 0)],
        sr=("DELIVERED", "prepaid", PREPAID, {"delivered": "2026-11-19 10:00:00"}))
    add(16, "2026-11-16T05:00:00Z", "cod", kit, cancelled=True, fin="VOIDED", sr=("CANCELED", "cod", charges(), {"awb": False}))
    add(17, "2026-11-27T05:00:00Z", "prepaid", kit, sr=("IN TRANSIT", "prepaid", PREPAID))
    add(18, "2026-11-05T05:00:00Z", "prepaid", kit, sr=("RTO DELIVERED", "prepaid",
                                                         charges(fr="200.00", applied="200.00", rto_c="90.00"),
                                                         {"rto_done": "2026-11-12 10:00:00"}))
    o, s = sr_pair(118, "18-C", "DELIVERED", "prepaid", PREPAID, delivered="2026-11-22 10:00:00",
                   created="14 Nov 2026, 10:00 AM")
    sro.append(o)
    srs.append(s)
    add(19, "2026-10-02T05:00:00Z", "cod", kit, fin="PENDING", ful="UNFULFILLED",
        sr=("NEW", "cod", charges(), {"awb": False}))  # never shipped: stale
    (root / "inputs" / "source" / "shopify_orders.json").write_text(json.dumps({"orders": sp}), encoding="utf-8")
    (root / "inputs" / "source" / "shiprocket_pull.json").write_text(json.dumps({"orders": sro, "shipments": srs}),
                                                                      encoding="utf-8")
    with (root / "meta" / "insights_account_daily.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date_start", "spend", "purchases", "purchase_value"])
        for d in range(1, 31):
            w.writerow([f"2026-11-{d:02d}", 1000, 1, 2799])
    fi.land(root)
    return root


@pytest.fixture()
def brand(tmp_path):
    return make_brand(tmp_path)


def _orders(rep):
    return {o["order"]: o for o in rep["orders"]}


# ------------------------------------------------------------------ maths units

def test_gst_maths_on_a_gst_inclusive_price():
    tax = fe.Tax(settings())
    g = tax.output(2799.0)
    assert round(g, 2) == 426.97
    assert round(2799.0 - g, 2) == 2372.03


def test_shipping_shown_after_gst_but_its_gst_still_credited():
    tax = fe.Tax(settings())
    shown, itc, reserve = tax.cost(100.0, "shipping")
    assert (round(shown, 2), round(itc, 2), round(reserve, 2)) == (118.0, 18.0, 18.0)
    shown, itc, reserve = tax.cost(100.0, "ads")
    assert (shown, round(itc, 2), reserve) == (100.0, 18.0, 0.0)


def test_recipe_cogs_for_a_part_order_and_a_kit(brand):
    c = fe.Costing.load(brand)
    assert c.kit_cost == KIT_COST
    part = c.price([([SET4], 3), ([OUTLET], 1), (["Free Gift"], 1)])
    assert part["has_kit"] is False and part["packaging"] == 20
    assert part["total"] == 3 * 20 + 35 + 20 and part["unmatched"] == []
    kit = c.price([([f"Get the {KIT} today"], 1)])
    assert kit["has_kit"] is True and kit["packaging"] == 0 and kit["total"] == KIT_COST
    unknown = c.price([(["Mystery item"], 1)])
    assert unknown["unmatched"] == ["Mystery item"] and unknown["lines"][0]["cogs"] == 0


def test_price_items_calculator(brand):
    res = fe.price_items(brand, [{"product": "Corner Guards", "qty": 3}, {"product": OUTLET, "qty": 1}])
    assert res["total"] == 115.0 and res["packaging"] == 20.0
    assert fe.price_items(brand, [{"product": KIT, "qty": 2}])["total"] == 2 * KIT_COST


# ------------------------------------------------------------------ landers

def test_lander_writes_contract_files_without_personal_data(brand):
    inp = brand / "inputs"
    for f in ("orders.csv", "order_lines.csv", "shipments.csv"):
        text = (inp / f).read_text(encoding="utf-8")
        assert "Jane" not in text and "Doeface" not in text and "example.com" not in text, f
    head = (inp / "order_lines.csv").read_text(encoding="utf-8").splitlines()[0].split(",")
    from core.connect.landing import ORDER_COLUMNS
    assert head == ORDER_COLUMNS
    sh_head = (inp / "shipments.csv").read_text(encoding="utf-8").splitlines()[0].split(",")
    from core.engine.shipping import CONTRACT
    assert sh_head[:len(CONTRACT)] == CONTRACT and len(set(sh_head)) == len(sh_head)
    orders = {r["order_id"]: r for r in csv.DictReader((inp / "orders.csv").open(encoding="utf-8"))}
    assert orders["99"]["owner_test"] == "true" and orders["99"]["excluded_reason"]
    assert orders["14"]["payment_mode"] == "prepaid" and orders["2"]["payment_mode"] == "cod"
    assert orders["14"]["created_at"].endswith("+05:30")
    lines = list(csv.DictReader((inp / "order_lines.csv").open(encoding="utf-8")))
    assert not any(ln["order_id"] in ("99", "16") for ln in lines)  # owner test and cancelled orders stay out
    l14 = next(ln for ln in lines if ln["order_id"] == "14")
    assert l14["price"] == "2500.00" and l14["discount"] == "299.00" and l14["status"] == "delivered"


def test_lander_charge_semantics_rto_dispute_reshipment_and_cancelled(brand):
    sh = {r["order_id"]: r for r in csv.DictReader((brand / "inputs" / "shipments.csv").open(encoding="utf-8"))}
    rto = sh["10"]  # freight 250 = applied 300 - COD 50 reversed; return freight 120
    assert rto["status"] == "rto" and float(rto["freight_fwd"]) == 250 and float(rto["cod_fee"]) == 0
    assert float(rto["rto_freight"]) == 120 and float(rto["shipping_cost"]) == 370
    dl = sh["3"]
    # the COD charge on a shipment is only the courier's quote: kept as cod_quote, never booked as a fee
    assert float(dl["freight_fwd"]) == 250 and float(dl["cod_fee"]) == 0 and float(dl["cod_quote"]) == 50
    assert float(dl["shipping_cost"]) == 250 and dl["ship_source"] == "shipment"
    dispute = sh["2"]
    assert float(dispute["weight_extra"]) == 100 and float(dispute["shipping_cost"]) == 350
    resh = sh["18"]  # first leg 200 + return 90, reshipment 200; outcome follows the reshipment
    assert resh["status"] == "delivered" and float(resh["shipping_cost"]) == 490
    assert resh["reshipments"] == "1" and resh["rto_shipments"] == "1"
    assert sh["16"]["cancelled"] == "true" and float(sh["16"]["shipping_cost"] or 0) == 0
    assert sh["13"]["freight_missing"] == "true" and sh["13"]["shipping_cost"] == ""


def test_browser_js_reads_the_token_and_strips_personal_data(brand):
    js = fi.browser_js(brand)
    assert "satellizer_token" in js and "apiv2.shiprocket.in/v1/" in js and "per_page=100" in js
    assert "customer_name" not in json.loads(js.split("ORDER_KEYS = ")[1].split(", CHARGE_KEYS")[0])


# ------------------------------------------------------------------ engine

def test_prepaid_discount_gateway_and_outcomes(brand):
    rep = fe.report(brand, end=END)
    o = _orders(rep)
    p = o["#14"]
    assert p["discount"] == 299 and p["collected"] == 2500
    assert p["net_revenue"] == round(2500 / 1.18, 2) and p["gst"] == round(2500 - 2500 / 1.18, 2)
    assert p["gateway"] == 50.0  # 2% of what was collected, ex GST
    assert o["#99"]["excluded"] and o["#99"]["outcome"] == "excluded"
    assert o["#16"]["outcome"] == "cancelled" and o["#16"]["contribution"] == 0
    assert o["#19"]["outcome"] == "stale" and o["#19"]["net_revenue"] == 0
    assert o["#18"]["outcome"] == "delivered"
    h = rep["headline"]
    assert h["orders_excluded"] == 1 and h["orders_real"] == 18 and h["orders_cancelled"] == 1 and h["orders_stale"] == 1


def test_rto_reverses_revenue_and_cogs_but_keeps_freight(brand):
    o = _orders(fe.report(brand, end=END))["#10"]
    assert o["outcome"] == "rto" and o["net_revenue"] == 0 and o["gst"] == 0 and o["cogs"] == 0
    assert o["shipping"] == round(370 * 1.18, 2) and o["contribution"] == -round(370 * 1.18, 2)


def test_part_order_cogs_in_the_report(brand):
    o = _orders(fe.report(brand, end=END))["#15"]
    assert o["cogs"] == 3 * 20 + 35 + 20


def test_open_order_expected_value_uses_observed_rto_rate(brand):
    rep = fe.report(brand, end=END)
    assert rep["headline"]["rto_rate"]["cod"] == 0.2  # 2 RTO of 10 finished COD orders
    assert rep["headline"]["rto_rate"]["prepaid"] == 0.03  # 3 finished prepaid < 5: fallback
    o = _orders(rep)["#12"]
    assert o["outcome"] == "open" and o["p_rto"] == 0.2
    assert o["net_revenue"] == round(0.8 * 2799 / 1.18, 2)
    assert o["cogs"] == round(0.8 * KIT_COST, 2)
    # forward freight 250 (the shipment's 300 less its COD quote 50), the COD fee quote kept only if delivered (0.8),
    # expected return freight at the observed average return freight (110)
    assert o["shipping"] == round((250 + 0.8 * 50 + 0.2 * 110) * 1.18, 2)
    new = _orders(rep)["#13"]  # no bill yet: recent COD average (forward incl. COD fee) by mode and zone
    assert new["shipping_basis"] == "estimate" and new["shipping"] > 0
    assert {a["key"]: a["basis"] for a in rep["assumptions"]}["rto_rate_cod"] == "fact"


def test_balance_sheet_balances(brand):
    rep = fe.report(brand, end=END)
    bs = rep["balance_sheet"]
    assert bs["check"] == 0
    assert round(bs["totals"]["assets"] - bs["totals"]["liabilities"] - bs["totals"]["equity"], 1) == 0
    cash = next(x for x in bs["assets"] if x["key"] == "cash")["value"]
    assert cash >= 0 and rep["headline"]["cash"] == cash
    assert any("derived" in x["label"] for x in bs["equity"])


def test_balance_sheet_balances_with_stated_founder_money_and_a_range(tmp_path):
    root = make_brand(tmp_path, capital={"founder_equity_in": 100000})
    rep = fe.report(root, start="2026-11-01", end=END)
    assert rep["balance_sheet"]["check"] == 0
    assert rep["income_statement"]["months"] == ["2026-11"]
    assert rep["cash_flow"]["opening_cash"] != 0
    eq = {x["key"]: x for x in rep["balance_sheet"]["equity"]}
    assert eq["founder_money_in"]["value"] == 100000 and eq["founder_money_in"]["basis"] == "owner"


def test_income_statement_ties_to_order_contributions(brand):
    rep = fe.report(brand, end=END)
    t = {ln["key"]: ln["total"] for ln in rep["income_statement"]["lines"]}
    contrib = sum(o["contribution"] for o in rep["orders"])
    assert abs(contrib - t["contribution"]) < 0.05
    marketing = t["marketing_meta"] + t["marketing_influencer"] + t["marketing_other"]
    opex = sum(v for k, v in t.items() if k.startswith("opex_"))
    assert abs(contrib - marketing - opex - t["income_tax"] - t["net_income"]) < 0.05
    assert t["marketing_meta"] == 30000 and t["marketing_influencer"] == 1000
    assert t["opex_software"] == 1000 and t["opex_one_off"] == 300  # Oct + Nov software, one-off samples
    assert abs(t["gross_sales"] - t["discounts"] - t["returns"] - t["gst_collected"] - t["net_revenue"]) < 0.05


def test_gst_ledger_and_cash_flow_shapes(brand):
    rep = fe.report(brand, end=END)
    g = {ln["key"]: ln for ln in rep["gst"]["lines"]}
    assert set(g) == {"output_gst", "itc_ads", "itc_cogs", "itc_shipping", "itc_gateway", "itc_opex", "net_payable"}
    assert g["itc_ads"]["total"] == 5400  # 18% on 30,000 of Meta spend
    assert abs(g["output_gst"]["total"] - sum(v["total"] for k, v in g.items() if k.startswith("itc_"))
               - g["net_payable"]["total"]) < 0.05
    cf = rep["cash_flow"]
    assert {"months", "lines", "closing_cash"} <= set(cf)
    meta = next(ln for ln in cf["lines"] if ln["key"] == "meta_ads")
    assert meta["total"] == 35400 and meta["sign"] == -1


def test_report_contract_keys(brand):
    rep = fe.report(brand, end=END)
    for k in ("brand", "currency", "as_of", "range", "enabled", "sources", "assumptions", "headline", "income_statement",
              "gst", "cash_flow", "balance_sheet", "unit_economics", "orders", "shipping", "cogs", "warnings"):
        assert k in rep, k
    for k in ("net_revenue", "gross_profit", "contribution_after_marketing", "net_income", "orders_real", "orders_excluded",
              "rto_rate", "meta_spend", "cac_meta", "breakeven_roas", "cash", "estimate_share"):
        assert k in rep["headline"], k
    ue = rep["unit_economics"]
    assert ue["windows"] == ["last_14d", "all_time"]
    for mode in ("prepaid", "cod", "all"):
        for w in ue["windows"]:
            assert set(fe.UE_KEYS) <= set(ue["by_mode"][mode][w])
    ln = rep["income_statement"]["lines"][0]
    assert {"key", "label", "values", "total", "basis", "level", "kind", "pct_of_net_revenue"} <= set(ln)
    for k in ("by_courier", "by_zone", "by_state", "by_mode", "avg_last_14d", "rto_by_mode", "rto_by_state"):
        assert k in rep["shipping"], k
    assert rep["cogs"]["kit_cost"] == KIT_COST and rep["cogs"]["bom"] and rep["cogs"]["recipes"]
    order = rep["orders"][0]
    for k in ("order", "date", "mode", "status", "outcome", "products", "collected", "net_revenue", "cogs", "shipping",
              "shipping_basis", "gateway", "p_rto", "contribution", "state", "zone", "courier", "excluded"):
        assert k in order, k
    json.dumps(rep)  # serialisable


def test_unit_economics_cac_and_breakeven(brand):
    rep = fe.report(brand, end=END)
    ue = rep["unit_economics"]
    allt = ue["by_mode"]["all"]["all_time"]
    counted = rep["headline"]["orders_counted"]
    assert allt["cac_meta"] == round(30000 / counted, 2)
    assert ue["last_14d_breakeven_cac"] == ue["by_mode"]["all"]["last_14d"]["contribution"]
    cur = rep["break_even"]["current"]
    assert ue["breakeven_cac"] == cur["cac"] and rep["headline"]["breakeven_roas"] == ue["breakeven_roas"] == cur["roas"]


def test_warnings_name_what_needs_the_owner(brand):
    w = " ".join(fe.report(brand, end=END)["warnings"])
    assert "#99" in w and "#19" in w  # excluded test order, never-shipped order
    assert "loose parts" in w  # prepaid discount on a part order
    assert "weight disputes" in w
    assert "#18" in w  # reshipment


def test_missing_founder_yaml_gives_defaults(tmp_path):
    s = fe.load_settings(tmp_path)
    assert s["founder_mode"] is False and s["gst"]["rate"] == 0.18


# ------------------------------------------------------------------ courier passbook, COD payouts, platform bills, break-even

def _epoch(day: str) -> str:
    from datetime import datetime, timezone
    return str(int(datetime.fromisoformat(day + "T06:00:00").replace(tzinfo=timezone.utc).timestamp()))


PASSBOOK = "\n".join([
    "# test passbook: created_at,channel_order_id,awb,code,net,dispute",
    "#PASSBOOK",
    "3-Nov-2026 10:00,2,AWB2,F,250.00,",
    "3-Nov-2026 10:00,2,AWB2,C,50.00,",
    "9-Nov-2026 10:00,2,AWB2,W,100.00,rej",
    "3-Nov-2026 10:00,3,AWB3,F,250.00,",          # delivered COD, never billed a COD fee
    "4-Nov-2026 10:00,4,AWB4,F,250.00,",
    "4-Nov-2026 10:00,4,AWB4,C,50.00,",
    *[f"5-Nov-2026 10:00,{n},AWB{n},F,250.00," for n in range(5, 10)],
    "10-Nov-2026 09:00,10,OLD10,F,250.00,",        # first AWB, then re-assigned (reversal = old F + C)
    "10-Nov-2026 09:00,10,OLD10,C,50.00,",
    "10-Nov-2026 10:00,10,OLD10,FR,-300.00,",
    "10-Nov-2026 10:00,10,AWB10,F,250.00,",
    "10-Nov-2026 10:00,10,AWB10,C,50.00,",
    "20-Nov-2026 10:00,10,AWB10,CR,-50.00,",       # return to origin: COD fee reversed, return freight + weight
    "20-Nov-2026 10:00,10,AWB10,R,120.00,",
    "20-Nov-2026 10:00,10,AWB10,RW,30.00,",
    "11-Nov-2026 10:00,11,AWB11,F,250.00,",
    "11-Nov-2026 10:00,11,AWB11,C,50.00,",
    "20-Nov-2026 10:00,11,AWB11,CR,-50.00,",
    "20-Nov-2026 10:00,11,AWB11,R,120.00,",
    "25-Nov-2026 10:00,12,AWB12,F,250.00,",
    "25-Nov-2026 10:00,12,AWB12,C,50.00,",
    "14-Nov-2026 10:00,14,AWB14,F,200.00,",
    "15-Nov-2026 10:00,15,AWB15,F,200.00,",
    "16-Nov-2026 10:00,16,AWB16,F,200.00,",        # label then cancelled: credited back
    "17-Nov-2026 10:00,16,AWB16,X,-200.00,",
    "27-Nov-2026 10:00,17,AWB17,F,200.00,",
    "28-Nov-2026 10:00,17,AWB17,W,40.00,acc",
    "5-Nov-2026 10:00,18,AWB18,F,200.00,",
    "12-Nov-2026 10:00,18,AWB18,R,90.00,",
    "14-Nov-2026 10:00,18-C,AWB118,F,200.00,",      # reshipment folds into order 18
    "20-Nov-2026 10:00,777,AWB777,F,100.00,",      # a reference that is no store order
    "#REMIT created_at_epoch,cod_payable,deduction,recharged_to_wallet,reversal,remitted",
    f"{_epoch('2026-11-15')},8397.00,30.00,0.00,0.00,8367.00",
    f"{_epoch('2026-11-25')},5598.00,100.00,98.00,0.00,5400.00",
]) + "\n"
PASSBOOK_TOTAL = (250 + 50 + 100 + 250 + 250 + 50 + 5 * 250 + (250 + 50 - 300 + 250 + 50 - 50 + 120 + 30) +
                  (250 + 50 - 50 + 120) + 300 + 200 + 200 + 0 + 240 + 490 + 100)

BILLING = "\n".join([
    "# test platform bills",
    "#BILLS invoice,issued,total_paid,transaction_fees,apps,subscription,subscription_credit",
    "A1,2026-10-23,120.00,0,100.00,20.00,-20.00",
    "B2,2026-11-22,55.98,55.98,0,0,0",
    "upcoming,2026-12-22,27.99,27.99,0,,",
    "#CHARGES",
    "created_at,category,billed_inr,invoice,orders,rate,service_period,description",
    '2026-11-28T06:55:15Z,order_commission,27.99,upcoming,1,0.01,,"Orders from a to b"',
    '2026-11-14T06:55:15Z,order_commission,55.98,B2,1,0.02,,"Orders from a to b"',
    '2026-10-23T07:43:54Z,subscription_fee,20.0,A1,,,2026-10-23..2026-11-22,"Subscription Fee"',
    '2026-10-05T08:14:44Z,application_fee,100.0,A1,,,2026-10-05..2026-11-04,"A page builder app"',
]) + "\n"


def ledger_brand(tmp_path, **over):
    over.setdefault("gst", {"shipping_rates_include_gst": True})
    root = make_brand(tmp_path, **over)
    (root / "inputs" / "source" / "shiprocket_passbook_compact.txt").write_text(PASSBOOK, encoding="utf-8")
    fi.land(root)
    return root


@pytest.fixture()
def lbrand(tmp_path):
    return ledger_brand(tmp_path)


def test_passbook_parsers_compact_and_raw_shapes():
    pb, rm = fi.parse_passbook_compact(PASSBOOK)
    cats = {e["category"] for e in pb}
    assert cats == set(fi.LEDGER_CATEGORIES)
    assert round(sum(e["amount"] for e in pb), 2) == PASSBOOK_TOTAL
    assert [e["dispute"] for e in pb if e["category"] == "weight_extra_forward"] == ["rejected", "accepted"]
    assert len(rm) == 2 and rm[0]["deduction"] == 30 and rm[1]["moved_to_wallet"] == 98
    raw = [{"awb_code": "A", "category": "Freight Charges", "debit": "100", "credit": "0", "created_at": "01-Nov-2026 10:00:00",
            "description": "", "channel_order_id": "5"},
           {"awb_code": "A", "category": "Forward Excess Weight Charge", "debit": "40", "credit": "0",
            "created_at": "02-Nov-2026 10:00:00", "description": "Weight charge dispute rejected by courier", "channel_order_id": "5"},
           {"awb_code": "B", "category": "Freight Charge Reversed", "debit": "0", "credit": "120",
            "created_at": "02-Nov-2026 10:00:00", "description": "Awb Re-Assigned to A; Freight Charges Reversed", "channel_order_id": "5"},
           {"awb_code": "", "category": "Recharge", "debit": "0", "credit": "5000", "created_at": "02-Nov-2026 10:00:00",
            "description": "wallet", "channel_order_id": ""}]
    ents, skipped = fi.passbook_entries(raw)
    assert [e["category"] for e in ents] == ["forward_freight", "weight_extra_forward", "awb_reassign_reversal"]
    assert ents[1]["dispute"] == "rejected" and ents[2]["amount"] == -120 and skipped == {"Recharge": 1}
    rem = fi.remittance_rows([{"created_at": 1794516065, "cod_payble": 2799, "deduction_value": 30, "recharge_value": 658.96,
                               "reversal_value": 0, "remitted_value": 2110.04, "utr": "SECRET123"}])
    assert rem[0]["remitted"] == 2110.04 and "utr" not in rem[0] and "SECRET123" not in json.dumps(rem)
    led = fi.ledger_rows([{"date": "2026-11-01T10:00:00", "order_ref": "18-C", "awb": "X", "category": "forward_freight",
                           "amount": 1.0, "dispute": ""}], {"18"})
    assert led[0]["order_id"] == "18" and led[0]["reship"] == "true"


def test_browser_js_pulls_the_passbook_and_payouts_without_utr(brand):
    js = fi.browser_js(brand)
    assert "account/details/passbook" in js and "account/details/remittance" in js
    assert "utr" not in fi.SR_REMIT_KEYS and "utr" not in js.split("REMIT_KEYS = ")[1].split(";")[0]


def test_ledger_lands_and_wins_over_the_shipment_quote(lbrand):
    inp = lbrand / "inputs"
    led = list(csv.DictReader((inp / "shipping_ledger.csv").open(encoding="utf-8")))
    assert round(sum(float(r["amount"]) for r in led), 2) == PASSBOOK_TOTAL
    assert {r["order_id"] for r in led if r["reship"] == "true"} == {"18"}
    sh = {r["order_id"]: r for r in csv.DictReader((inp / "shipments.csv").open(encoding="utf-8"))}
    assert sh["3"]["ship_source"] == "ledger" and float(sh["3"]["cod_fee"]) == 0 and float(sh["3"]["shipping_cost"]) == 250
    assert float(sh["10"]["freight_fwd"]) == 200 and float(sh["10"]["cod_fee"]) == 50  # re-assigned AWB, fee reversed once
    assert float(sh["10"]["shipping_cost"]) == 400
    assert len(list(csv.DictReader((inp / "cod_remittances.csv").open(encoding="utf-8")))) == 2


def test_engine_books_the_passbook_exactly_with_separate_lines(lbrand):
    rep = fe.report(lbrand, end=END)
    rec = rep["shipping"]["reconciliation"]
    assert rec["passbook_total"] == PASSBOOK_TOTAL and rec["difference"] == 0
    assert rec["booked_not_on_a_real_order"] == 100  # the reference that is no store order
    t = {ln["key"]: ln for ln in rep["income_statement"]["lines"]}
    assert t["ship_weight"]["total"] == 170 and t["ship_weight"]["basis"] == "fact"  # 100 rejected + 40 accepted + 30 return
    assert t["ship_other"]["total"] == 100 and t["ship_other"]["parent"] == "shipping"
    assert t["cod_remittance_fee"]["total"] == 130 and t["cod_remittance_fee"]["label"] == "COD remittance fee"
    kids = sum(t[k]["total"] for k in ("ship_forward", "ship_cod_fee", "ship_weight", "ship_rto", "ship_other"))
    assert abs(kids - t["shipping"]["total"]) < 0.05
    assert abs(t["shipping"]["total"] - (PASSBOOK_TOTAL + rec["estimates_on_top"])) < 0.05  # GST-inclusive: as paid
    assert rep["balance_sheet"]["check"] == 0
    g = {ln["key"]: ln["total"] for ln in rep["gst"]["lines"]}
    assert g["itc_shipping"] > 0
    o = _orders(rep)
    assert o["#3"]["shipping_cod_fee"] == 0 and o["#3"]["shipping_source"] == "ledger"
    assert o["#16"]["outcome"] == "cancelled" and o["#16"]["shipping"] == 0  # label cancelled and credited back


def test_one_rto_end_to_end(lbrand):
    rep = fe.report(lbrand, end=END)
    o = _orders(rep)
    # forward 250, COD fee 50 charged and reversed, return freight 120: the order loses 370 (as paid, GST incl.)
    assert o["#11"]["shipping"] == 370 and o["#11"]["shipping_cod_fee"] == 0 and o["#11"]["contribution"] == -370
    assert o["#10"]["shipping_forward"] == 200 and o["#10"]["shipping_rto"] == 120 and o["#10"]["shipping_weight"] == 30
    by = rep["unit_economics"]["by_outcome"]["cod_rto"]
    assert by["orders"] == 2 and by["cod_fee_charged"] == 75 and by["cod_fee_reversed"] == -50
    cur = rep["break_even"]["current"]["per_mode"]["cod"]["rto"]
    assert cur["cod_fee_charged"] == -cur["cod_fee_reversed"] and cur["contribution"] < 0


def test_cod_fee_only_when_the_courier_billed_it(lbrand):
    rep = fe.report(lbrand, end=END)
    cs = rep["shipping"]["courier_stats"]
    assert cs["cod_orders_shipped"] == 11 and cs["cod_orders_billed_a_fee"] == 5 and cs["cod_fee_rows_billed_late"] == 0
    o = _orders(rep)
    assert o["#12"]["shipping_cod_fee"] == round((50 - 0.2 * 50), 2)  # billed; reversed if it comes back (RTO rate 0.2)
    new = o["#13"]  # no label yet: expected fee = the share of COD orders billed one x the observed fee rate
    assert new["shipping_basis"] == "estimate" and 0 < new["shipping_cod_fee"] < 50


def test_cod_cash_lands_on_the_payout_dates(lbrand):
    rep = fe.report(lbrand, end=END)
    cf = {ln["key"]: ln for ln in rep["cash_flow"]["lines"]}
    assert cf["cash_in_cod"]["total"] == 8397 + 5598 and cf["cash_in_cod"]["basis"] == "fact"
    assert cf["cod_remittance_fee"]["total"] == 130
    recv = next(x for x in rep["balance_sheet"]["assets"] if x["key"] == "cod_receivable")
    assert recv["value"] == 8 * 2799 - (8397 + 5598) and recv["basis"] == "fact"
    assert rep["headline"]["cod_receivable"] == recv["value"] and rep["balance_sheet"]["check"] == 0


def test_weight_disputes_line_and_net_income_if_refunded(lbrand):
    rep = fe.report(lbrand, end=END)
    h = rep["headline"]
    assert h["weight_disputes"] == 170 and h["net_income_if_weight_disputes_refunded"] == round(h["net_income"] + 170, 2)
    wt = rep["shipping"]["weight_dispute_totals"]
    assert (wt["rejected"], wt["accepted"], wt["return_leg"]) == (100, 40, 30)
    assert {d["status"] for d in rep["shipping"]["weight_disputes"]} == {"rejected", "accepted", "return leg"}
    assert any("weight disputes" in w for w in rep["warnings"])


def test_net_income_under_both_gst_readings_of_courier_figures(lbrand):
    rep = fe.report(lbrand, end=END)
    sv = rep["sensitivity"]["shipping_rates_include_gst"]
    assert sv["setting"] is True and sv["net_income_other_reading"] < sv["net_income"]
    assert sv["shipping_as_shown_other_reading"] > sv["shipping_as_shown"]


def test_platform_bills_parse_and_book(tmp_path):
    rows = fi.parse_platform_billing(BILLING)
    by = {(r["category"], r["invoice"]): r for r in rows}
    assert by[("plan_credit", "A1")]["amount"] == "-20.00" and by[("transaction_fee", "upcoming")]["paid_on"] == ""
    assert by[("app", "A1")]["paid_on"] == "2026-10-23"
    root = make_brand(tmp_path, platform_fee={"name": "StorePlatform", "fee_pct": 0.02, "applies_to": "prepaid",
                                               "fee_gst": 0, "plan_monthly": 500})
    (root / "inputs" / "source" / "storeplatform_billing.txt").write_text(BILLING, encoding="utf-8")
    fi.land(root)
    rep = fe.report(root, end=END)
    t = {ln["key"]: ln for ln in rep["income_statement"]["lines"]}
    assert t["platform_fees"]["label"] == "StorePlatform transaction fee"
    assert t["platform_fees"]["total"] >= 83.97  # the billed fees, plus the rate on prepaid orders not billed yet
    assert t["opex_platform_plan"]["total"] == 0 and t["opex_platform_apps"]["total"] == 100
    pay = next(x for x in rep["balance_sheet"]["liabilities"] if x["key"] == "payables")
    assert pay["value"] >= 27.99 and rep["balance_sheet"]["check"] == 0
    fixed = rep["break_even"]["current"]["after_fixed_costs"]
    assert any(x["amount"] == 500 for x in fixed["lines"])


def test_opex_items_are_gst_inclusive_lines_with_input_credit(tmp_path):
    root = make_brand(tmp_path, gst={"input_credit_on": ["ads", "cogs", "shipping", "gateway", "opex"]},
                      opex_items=[{"name": "Mail suite", "amount": 118, "category": "software", "gst_included": True}])
    rep = fe.report(root, end=END)
    t = {ln["key"]: ln for ln in rep["income_statement"]["lines"]}
    assert t["opex_item_mail_suite"]["total"] == 200 and t["opex_item_mail_suite"]["parent"] == "opex_software"
    assert t["opex_software"]["total"] == 1000 + 200  # 500 a month own + the item, Oct and Nov
    g = {ln["key"]: ln["total"] for ln in rep["gst"]["lines"]}
    assert g["itc_opex"] == 36 and rep["balance_sheet"]["check"] == 0


def test_gateway_export_overrides_the_fee_rate(tmp_path):
    root = make_brand(tmp_path)
    (root / "inputs" / "gateway_ledger.csv").write_text(
        "payment_id,order_receipt,amount,fee,tax,method,created_at,status\n"
        "pay_1,#14,2500,59.00,9.00,upi,2026-11-14,captured\n", encoding="utf-8")
    o = _orders(fe.report(root, end=END))
    assert o["#14"]["gateway"] == 50 and o["#14"]["gateway_basis"] == "fact"
    assert o["#17"]["gateway_basis"] == "estimate"


def test_kit_orders_discount_skips_part_orders(tmp_path):
    root = make_brand(tmp_path, pricing={"prepaid_discount_applies_to": "kit_orders"})
    o = _orders(fe.report(root, end=END))
    assert o["#15"]["discount"] == 0 and o["#14"]["discount"] == 299
    lines = [ln for ln in csv.DictReader((root / "inputs" / "order_lines.csv").open(encoding="utf-8")) if ln["order_id"] == "15"]
    assert all(float(ln["discount"]) == 0 for ln in lines)


def test_price_periods_find_a_price_change():
    from datetime import date as D
    def row(day, gross):
        return {"date": D(2026, 10, day), "gross": gross, "excluded": False, "is_kit_order": True, "kits": 1, "units": 1}
    rows = [row(d, 3299) for d in range(1, 8)] + [row(8, 2999)] + [row(d, 2799) for d in range(10, 20)]
    p = fe._price_periods(rows)
    assert [x["price"] for x in p] == [3299, 2799] and p[0]["other_prices"] == 1 and p[-1]["current"]
    assert p[1]["from"] == "2026-10-10" and p[1]["orders"] == 10


def test_break_even_for_a_brand_with_many_products_uses_the_average_order(tmp_path):
    root = make_brand(tmp_path)
    bom = root / "inputs" / "bom.csv"
    rows = list(csv.DictReader(bom.open(encoding="utf-8")))
    with bom.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows({**r, "pieces_per_kit": 0} for r in rows)
    rep = fe.report(root, end=END)
    cur = rep["break_even"]["current"]
    assert cur["price"] == cur["store_gross_per_order"]
    assert 0 < cur["per_mode"]["prepaid"]["delivered"]["goods"] < cur["price"]


def test_break_even_blended_and_current_from_the_data(lbrand):
    rep = fe.report(lbrand, end=END)
    be = rep["break_even"]
    cur, bl = be["current"], be["blended"]
    assert cur["price"] == 2799 and cur["per_mode"]["prepaid"]["collected"] == 2500
    mix = cur["mix"]["prepaid"]
    want = mix * cur["per_mode"]["prepaid"]["expected_contribution"] + (1 - mix) * cur["per_mode"]["cod"]["expected_contribution"]
    assert abs(cur["cac"] - want) < 0.05 and abs(cur["roas"] - 2799 / cur["cac"]) < 0.01
    assert bl["orders"] == rep["headline"]["orders_counted"] and bl["cac"] > 0
    assert rep["headline"]["breakeven_roas"] == cur["roas"] and rep["headline"]["breakeven_roas_blended"] == bl["roas"]
    names = {i["name"] for i in cur["inputs"]}
    assert any("COD fee" in n for n in names) and any("Return freight" in n for n in names)
    assert cur["if_weight_disputes_refunded"]["cac"] > cur["cac"]


def test_pack_reads_the_founder_break_even_and_gets_measured_costs(lbrand):
    assert fe.pack_breakeven(lbrand) is None  # no report yet
    rep = fe.report(lbrand, end=END)
    out = lbrand / "outputs" / "founder"
    out.mkdir(parents=True)
    (out / "report.json").write_text(json.dumps(rep), encoding="utf-8")
    assert fe.pack_breakeven(lbrand) == rep["break_even"]["current"]["roas"]
    ca = lbrand / "inputs" / "cost_assumptions.csv"
    ca.write_text("key,value,unit,basis,valid_from\nshipping_per_order,353,INR,guess,\nreturns_on,1,on/off,x,\n", encoding="utf-8")
    bb = lbrand / "brand_brain"
    bb.mkdir()
    (bb / "09_economics.md").write_text("# 09\n\n## Break-even (measured)\n\n- old guess 2.44\n\n## Next\n\nkeep\n", encoding="utf-8")
    done = fe.sync_pack(lbrand, rep)
    rows = {r["key"]: r for r in csv.DictReader(ca.open(encoding="utf-8"))}
    assert rows["shipping_per_order"]["value"] != "353" and rows["shipping_per_order"]["basis"].startswith("[observed]")
    assert rows["returns_on"]["value"] == "1" and "rto_cost_per_rto_order" in rows
    md = (bb / "09_economics.md").read_text(encoding="utf-8")
    assert "old guess" not in md and f"ROAS {rep['break_even']['current']['roas']}" in md and "## Next\n\nkeep" in md
    assert done["cost_assumptions"]["rto_rate_of_cod_pct"] == 20.0
    (lbrand / "founder.yaml").write_text(yaml.safe_dump({**settings(), "founder_mode": False}), encoding="utf-8")
    assert fe.pack_breakeven(lbrand) is None  # not a founder-mode brand: the pack keeps its own figure


def test_fixed_costs_prorate_equally_across_month_and_bifurcate(tmp_path):
    root = make_brand(tmp_path, gst={"input_credit_on": ["ads", "cogs", "shipping", "gateway", "opex"]},
                      opex_monthly={"employees": 0, "software": 600},
                      opex_items=[{"name": "Mail suite", "amount": 354, "category": "software", "gst_included": True}])
    # Single day on the 1st of November (30 days): gets 1/30 of 600 (= 20) + 1/30 of 300 ex-GST (= 10) = 30, NOT 900
    day1 = fe.report(root, start="2026-11-01", end="2026-11-01")
    day15 = fe.report(root, start="2026-11-15", end="2026-11-15")
    for rep in (day1, day15):
        t = {ln["key"]: ln for ln in rep["income_statement"]["lines"]}
        assert t["opex_software"]["total"] == 30.0
        assert t["opex_item_mail_suite"]["total"] == 10.0
        assert rep["headline"]["fixed_costs_recurring"] == 30.0
        assert rep["headline"]["fixed_costs_total"] == 30.0
        assert rep["headline"]["period_days"] == 1
        assert rep["balance_sheet"]["check"] == 0
        # Direct vs fixed section bifurcation
        assert t["net_revenue"]["section"] == "direct"
        assert t["contribution_after_marketing"]["section"] == "direct"
        assert t["opex_software"]["section"] == "fixed"
        assert t["net_income"]["section"] == "fixed"
    # Full month November sums back to 100% (600 + 300 = 900)
    full_nov = fe.report(root, start="2026-11-01", end="2026-11-30")
    assert full_nov["headline"]["fixed_costs_recurring"] == 900.0
    assert full_nov["balance_sheet"]["check"] == 0


def test_platform_subscription_amortizes_across_service_period_with_prepaid_asset(tmp_path):
    root = make_brand(tmp_path, platform_fee={"name": "StorePlatform", "fee_pct": 0.02, "applies_to": "prepaid",
                                               "fee_gst": 0, "plan_monthly": 500})
    (root / "inputs" / "source" / "storeplatform_billing.txt").write_text(BILLING, encoding="utf-8")
    fi.land(root)
    # App bill of 100 covers 2026-10-05..2026-11-04 (31 days), paid on 2026-10-23; plan (+20) and plan_credit (-20) net to 0.
    mid = fe.report(root, start="2026-10-01", end="2026-10-25")
    t = {ln["key"]: ln["total"] for ln in mid["income_statement"]["lines"]}
    assert t["opex_platform_plan"] == 0.0
    assert t["opex_platform_apps"] == round(100.0 * 21 / 31, 2)  # 21 elapsed days out of 31
    prepaid = next(x for x in mid["balance_sheet"]["assets"] if x["key"] == "prepaid_expenses")
    assert prepaid["value"] == round(100.0 * 10 / 31, 2)        # 10 future days paid upfront
    assert mid["balance_sheet"]["check"] == 0


def test_rto_order_saves_gst_recovers_cogs_and_only_loses_freight(lbrand):
    rep = fe.report(lbrand, end=END)
    o = _orders(rep)["#11"]
    assert o["outcome"] == "rto"
    assert o["collected"] == 0.0 and o["net_revenue"] == 0.0 and o["gst"] == 0.0 and o["cogs"] == 0.0
    assert o["gst_saved"] == round(2799.0 * 0.18 / 1.18, 2)
    assert o["cogs_recovered"] == KIT_COST
    assert o["contribution"] == -(o["shipping_forward"] + o["shipping_rto"])
    by = rep["unit_economics"]["by_outcome"]["cod_rto"]
    assert by["gst"] == 0.0 and by["gst_saved"] == round(2799.0 * 0.18 / 1.18, 2) and by["cogs_recovered"] == KIT_COST
    cur_rto = rep["break_even"]["current"]["per_mode"]["cod"]["rto"]
    assert cur_rto["gst_saved"] == round(2799.0 * 0.18 / 1.18, 2) and cur_rto["cogs_recovered"] == KIT_COST
    assert abs(cur_rto["freight_loss"] - (cur_rto["forward_freight"] + cur_rto["rto_freight"])) <= 0.02
    re_sum = rep["headline"]["rto_economics"]
    assert re_sum["rto_orders"] == 2 and re_sum["gst_saved"] > 0 and re_sum["cogs_recovered"] > 0


def test_order_rows_read_like_csv_dictreader_but_compact(tmp_path):
    """The big order files load as compact read-only rows that answer exactly like csv.DictReader's dicts."""
    p = tmp_path / "orders.csv"
    p.write_bytes("\ufefforder_id,status,amount\r\n1001,delivered,499\r\n\r\n1002,rto\r\n1003,delivered,499,extra\r\n".encode("utf-8"))
    with p.open(encoding="utf-8-sig", newline="") as fh:
        want = [{k: v for k, v in r.items() if k is not None} for r in csv.DictReader(fh)]
    got = fe._read_rows(p)
    assert [dict(r) for r in got] == want
    assert got[1]["amount"] is None and got[1].get("amount", "x") is None   # a short row, as DictReader fills it
    assert got[0].get("missing") is None and got[0].get("missing", 7) == 7 and "missing" not in got[0]
    with pytest.raises(KeyError):
        got[0]["missing"]
    assert "status" in got[0] and list(got[0]) == ["order_id", "status", "amount"]
    assert got[0]["status"] is got[2]["status"]   # one copy of a repeated value
    assert got[0]._ix is got[2]._ix                # the column names are shared too
    assert fe._read_rows(tmp_path / "absent.csv") == []


def test_order_records_answer_like_dicts():
    """The report's per-order working records are compact, but every dict use the engine makes still works."""
    o = fe._Order({"order_id": "1", "gross": 10.0, "sf": {"fwd": 1.0}})
    assert o["order_id"] == "1" and o.get("gross") == 10.0 and o.get("cogs") is None and o.get("cogs", 0) == 0
    assert "gross" in o and "cogs" not in o
    with pytest.raises(KeyError):
        o["cogs"]
    o["cogs"] = 3.0
    o.update({"p_rto": 0.1}, zone="A")
    o["not_a_listed_field"] = 1          # still works, kept aside
    assert o["cogs"] == 3.0 and o["p_rto"] == 0.1 and o["zone"] == "A" and o["not_a_listed_field"] == 1
    assert o.setdefault("w_rev", 2.0) == 2.0 and o.setdefault("w_rev", 5.0) == 2.0
    assert dict(o.items())["sf"] == {"fwd": 1.0} and set(o.keys()) >= {"order_id", "gross", "not_a_listed_field"}
    assert not hasattr(o, "__dict__") or o.__dict__ == {"not_a_listed_field": 1}


def test_sources_counts_match_a_full_read(tmp_path):
    p = tmp_path / "ledger.csv"
    p.write_text("date,amount" + chr(10) + "2026-11-02T10:00,5" + chr(10) + chr(10) + ",7" + chr(10) + "2026-11-09,1" + chr(10),
                 encoding="utf-8")
    rows = fe._read_csv(p)
    n, last = fe._count_and_last(p, "date")
    assert n == len(rows) == 3
    assert last == max((str(r.get("date") or "")[:10] for r in rows), default=None) == "2026-11-09"
    assert fe._count_and_last(p, "missing") == (3, None) and fe._count_and_last(tmp_path / "absent.csv") == (0, None)
    assert list(fe._iter_csv(p)) == rows and list(fe._iter_csv(tmp_path / "absent.csv")) == []


def test_ranges_that_end_on_the_same_day_share_one_base(brand, monkeypatch):
    """The per-order work runs once per end date; each range's report is the same as one built from scratch."""
    calls = []
    real = fe._order_rows
    monkeypatch.setattr(fe, "_order_rows", lambda *a, **k: calls.append(1) or real(*a, **k))
    end = max(o["date"] for o in fe.report(brand)["orders"])
    n0 = len(calls)
    a = fe.report(brand, start=end, end=end)
    b = fe.report(brand, start="2000-01-01", end=end)
    assert len(calls) - n0 <= 2   # one base for the books, one for the other GST reading
    fe.clear_base()
    assert json.dumps(fe.report(brand, start=end, end=end), sort_keys=True, default=str) == json.dumps(a, sort_keys=True, default=str)
    fe.clear_base()
    assert json.dumps(fe.report(brand, start="2000-01-01", end=end), sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
    a["warnings"].append("x")
    a["unit_economics"]["breakeven_cac"] = -1
    c = fe.report(brand, start=end, end=end)
    assert "x" not in c["warnings"] and c["unit_economics"]["breakeven_cac"] != -1   # reports never share parts


def test_the_base_is_rebuilt_when_the_data_changes_and_let_go_when_idle(brand, monkeypatch):
    import os
    import time as _t
    calls = []
    real = fe._order_rows
    monkeypatch.setattr(fe, "_order_rows", lambda *a, **k: calls.append(1) or real(*a, **k))
    fe.report(brand)
    n = len(calls)
    fe.report(brand)
    assert len(calls) == n
    f = brand / "inputs" / "orders.csv"
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
    fe.report(brand)
    assert len(calls) > n
    assert fe._BASE
    monkeypatch.setattr(fe, "_BASE_IDLE", 0.2)
    fe._BASE_LAST[0] = _t.monotonic() - 1
    fe._drop_idle_base()
    assert not fe._BASE


def test_cash_is_the_same_whatever_day_the_report_starts(brand):
    """The reorder screen reads cash from a one-day report on the data's last day: the same balance as the all-time
    report, without carrying every order."""
    full = fe.report(brand)
    end = fe.data_end(brand).isoformat()
    assert full["as_of"] == end
    one = fe.report(brand, start=end, end=end)
    assert one["headline"]["cash"] == full["headline"]["cash"]
    assert one["balance_sheet"] == full["balance_sheet"]
