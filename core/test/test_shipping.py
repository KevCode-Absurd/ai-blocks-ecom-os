"""Shipping analytics (optional): the shipments file lands with contract columns only, rates never flag a small
sample, location tickets always wait for the owner, the profit value for Meta becomes region-aware, and a brand with
no shipping data gets the empty state. Every brand here is a tmp folder: nothing is written into a real brand."""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from core import capi
from core.console import api, sources
from core.engine import shipping

REPO = Path(__file__).resolve().parents[2]
SERVE = REPO / "core" / "console" / "serve.py"

# state -> (pincode prefix, city, share of orders, COD RTO rate)
AREAS = {"Tamil Nadu": ("600", "Chennai", 0.25, 0.42), "Maharashtra": ("400", "Mumbai", 0.35, 0.12),
         "Karnataka": ("560", "Bengaluru", 0.30, 0.10), "Delhi": ("110", "New Delhi", 0.09, 0.15),
         "Goa": ("403", "Panaji", 0.01, 1.0)}


def make_brand(root: Path, n: int = 800, seed: int = 7, shipments: bool = True, meta: bool = True) -> Path:
    """A synthetic Indian COD brand: orders, margins, costs, Meta days and (optionally) a courier's shipments export
    with its own column names, a phone and a customer name that must never land."""
    rnd = random.Random(seed)
    (root / "inputs").mkdir(parents=True)
    (root / "meta").mkdir()
    (root / "brand_brain.json").write_text(json.dumps({"identity": {"currency": "INR", "market": "india_cod_heavy"},
                                                       "economics": {"cod_rto_pct": 20}}), encoding="utf-8")
    start = date(2026, 6, 1)
    orders, ship = [], []
    states = list(AREAS)
    weights = [AREAS[s][2] for s in states]
    camps = ["BL - TOF - Diwali Sale", "BL - Retargeting"]
    for i in range(n):
        st = rnd.choices(states, weights)[0]
        if st == "Goa" and sum(1 for o in ship if o["State"] == "Goa") >= 5:   # Goa: 5 orders, all RTO: too few to flag
            st = "Karnataka"
        pre, city, _, rto = AREAS[st]
        cod = rnd.random() < 0.6 or st == "Goa"
        day = start + timedelta(days=i % 150)
        camp = camps[0] if (st == "Tamil Nadu" and rnd.random() < 0.7) else rnd.choice(camps)
        orders.append({"order_id": f"O{i}", "line_id": 1, "customer_id": f"c{i}", "order_ts": f"{day} 10:00", "sku": "S1",
                       "product_name": "Gold Chain", "product_group": "Gold", "product_type": "Chain", "quantity": 1,
                       "price": 10300, "discount": 0, "payment_mode": "cod" if cod else "prepaid", "status": "completed",
                       "returned": False, "refund": 0, "utm_source": "meta", "utm_medium": "paid_social", "utm_campaign": camp,
                       "utm_content": "ad"})
        r = rnd.random()
        status = ("RTO Delivered" if cod and r < rto else "Returned" if r > 0.97 else "In Transit" if r > 0.95 else "Delivered")
        ship.append({"Order Number": f"#O{i}", "Pickup Date": str(day), "Pin Code": f"{pre}{rnd.randint(1, 3):03d}",
                     "City": city, "State": st, "Courier Name": "Xpress" if rnd.random() < 0.5 else "Bluedart",
                     "Payment Method": "COD" if cod else "Prepaid", "Shipment Status": status,
                     "Delivered Date": str(day + timedelta(days=4)), "Freight Charges": 90,
                     "Customer Name": "Asha Rao", "Customer Phone": "9876543210"})
    pd.DataFrame(orders).to_csv(root / "inputs" / "order_lines.csv", index=False)
    pd.DataFrame({"product_group": ["Gold", "*"], "product_type": ["*", "*"], "gross_margin_pct": [30, 30], "basis": "test"}) \
        .to_csv(root / "inputs" / "category_margins.csv", index=False)
    pd.DataFrame({"key": ["tax_pct_included_in_price", "shipping_per_order", "gateway_fee_pct_prepaid", "rto_rate_of_cod_pct",
                          "rto_cost_per_rto_order", "reverse_shipping_per_return"],
                  "value": [3, 100, 2, 20, 180, 80], "unit": "", "basis": "test"}).to_csv(root / "inputs" / "cost_assumptions.csv", index=False)
    if shipments:
        pd.DataFrame(ship).to_csv(root / "inputs" / "shipments.csv", index=False)
    if meta:
        days = pd.date_range(start, periods=150).strftime("%Y-%m-%d")
        acc = pd.DataFrame({"date_start": days, "date_stop": days, "month": [d[:7] for d in days], "spend": 1000.0,
                            "purchases": 3, "purchase_value": 3000.0, "impressions": 10000})
        acc.to_csv(root / "meta" / "insights_account_daily.csv", index=False)
        pd.concat([acc.assign(campaign_id=str(k + 1), campaign_name=c, spend=500.0, purchase_value=1500.0) for k, c in enumerate(camps)]) \
            .to_csv(root / "meta" / "insights_campaign_daily.csv", index=False)
    return root


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The synthetic brand, landed through dlt and the models like every other source."""
    from core.connect.dlt_sources import load
    from core.memory import models
    root = make_brand(tmp_path_factory.mktemp("s") / "brand-ship")
    load(root)
    models.build(root)
    return root


# ------------------------------------------------------------------ the file

def test_clean_maps_aliases_and_statuses_and_drops_personal_columns():
    df = pd.DataFrame({"Order Number": ["#1", "#2", "#2", "3"], "Pin Code": ["600042", "400001", "400001", ""],
                       "Shipment Status": ["RTO Delivered", "In Transit", "Delivered", "Charged back"],
                       "Delivered Date": ["2026-10-01", "2026-10-01", "2026-10-05", "2026-10-03"],
                       "Customer Name": ["A", "B", "B", "C"], "Phone": ["9", "9", "9", "9"], "Address 1": ["x", "x", "x", "x"]})
    c = shipping.clean(df.astype(str))
    assert list(c.columns) == shipping.CONTRACT
    assert c.set_index("order_id").status.to_dict() == {"1": "rto", "2": "delivered", "3": "chargeback"}   # latest per order
    assert not ({"customer_name", "phone", "address_1"} & set(c.columns))
    with pytest.raises(ValueError, match="order_id"):
        shipping.clean(pd.DataFrame({"Shipment Status": ["Delivered"]}))
    assert [shipping.status_of(x) for x in ("rto", "Returned to origin", "lost in transit", "Customer return", "NDR", "")] == \
        ["rto", "rto", "lost", "returned", "in_transit", "in_transit"]


def test_postcode_areas_for_india_us_and_letter_postcodes():
    assert capi.postal_prefix("600 042") == "600" and capi.postal_prefix("94107-1234") == "941"
    assert capi.postal_prefix("SW1A 1AA") == "SW1" and capi.postal_prefix("") is None and capi.postal_prefix("12") is None


def test_shipments_land_through_dlt_and_models_with_contract_columns_only(built):
    con = duckdb.connect(str(built / "warehouse.duckdb"), read_only=True)
    try:
        raw_cols = {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='raw' "
                                              "AND table_name='store_shipments'").fetchall()}
        n_raw, n_main = con.execute("SELECT (SELECT count(*) FROM raw.store_shipments), (SELECT count(*) FROM main.shipments)").fetchone()
        joined = con.execute("SELECT count(*) FROM main.shipments s JOIN main.orders_enriched o USING (order_id)").fetchone()[0]
        view = con.execute("SELECT sum(finished_orders) FROM safe.shipping_by_state").fetchone()[0]
    finally:
        con.close()
    assert not ({"customer_name", "customer_phone", "phone"} & raw_cols) and "pincode" in raw_cols
    assert n_raw == n_main == 800 and joined == 800 and view > 0
    from core.memory import safe_query
    assert safe_query.check("SELECT * FROM main.shipments") and not safe_query.check("SELECT * FROM safe.shipping_by_state")
    assert safe_query.private_path("clients/x/inputs/shipments.csv")


# ------------------------------------------------------------------ the maths

def test_wilson_interval():
    lo, hi = shipping.wilson(0, 10)
    assert lo == 0 and hi == pytest.approx(0.2775, abs=1e-3)
    lo, hi = shipping.wilson(5, 10)
    assert (round(lo, 4), round(hi, 4)) == (0.2366, 0.7634)
    assert shipping.wilson(0, 0) == (None, None)


def test_rates_flag_only_with_enough_orders_and_a_clear_gap(built):
    r = shipping.analyse(built, breakeven=2.8)
    assert r["connected"] and r["lead"] == "rto" and r["min_orders"] == 30
    by = {x["key"]: x for x in r["by"]["state"]}
    assert by["Tamil Nadu"]["flag"] == "high" and by["Tamil Nadu"]["ci_low"] > r["account_rate"]
    assert by["Goa"]["orders"] < 30 and by["Goa"]["rate"] == 1.0 and by["Goa"]["flag"] is None and not by["Goa"]["enough"]
    assert by["Karnataka"]["flag"] in ("low", None)
    assert {x["key"] for x in r["by"]["postal_prefix"]} >= {"600", "400", "560"}
    assert {x["key"] for x in r["by"]["payment_mode"]} == {"cod", "prepaid"}
    assert {x["key"] for x in r["by"]["courier"]} == {"Xpress", "Bluedart"}
    assert {x["key"] for x in r["by"]["campaign"]} == {"BL - TOF - Diwali Sale", "BL - Retargeting"}   # utm -> Meta campaign name
    assert r["by"]["product_group"][0]["key"] == "Gold"
    tn = by["Tamil Nadu"]
    # an RTO costs 2 x its freight (90); a return its product profit (10,300 / 1.03 x 30% = 3,000) plus the 80 pickup
    assert tn["money_lost"] == pytest.approx(tn["rto"] * 180 + tn["returned"] * 3080, abs=1)
    assert any(c["campaign"] == "BL - TOF - Diwali Sale" for c in r["campaign_into_flagged"])
    assert r["say"] and r["say"][0].startswith("RTO is highest in Tamil Nadu:") and "COD orders" in r["say"][0]


def test_location_tickets_are_proposals_that_always_ask_the_owner(built):
    from core.act import autonomy, notify
    r = shipping.analyse(built, breakeven=2.8, today=date(2026, 11, 28))
    tk = r["proposals"]["meta"]["tickets"]
    assert tk and all(t["action"] == "exclude_locations" for t in tk)
    t = next(t for t in tk if t["locations"][0]["value"] == "Tamil Nadu")
    assert t["ticket_id"].startswith("T-2026-11-28-L") and t["evidence"]["adjusted_roas"] < 2.8 and t["kind"] in ("exclude", "bid_down")
    assert autonomy.action_type(t) == "locations"
    with pytest.raises(ValueError, match="always asks"):
        autonomy.set_mode(None, "locations", "auto", by="owner")
    assert "Tamil Nadu" in notify.card(t)["title"]
    import sys
    sys.path.insert(0, str(REPO / "agents" / "d2c-meta-media-buyer"))
    import validators
    assert validators.run_all(t, {"guardrails": {"max_daily_spend": 1}})["verdict"] == "PASS"
    # a break-even that every area clears: no ticket
    assert shipping.analyse(built, breakeven=0.5)["proposals"]["meta"]["tickets"] == []


def test_store_and_audience_proposals_and_outputs(built):
    r = shipping.analyse(built, breakeven=2.8)
    st = r["proposals"]["store"]
    assert st["rows"] and all(x["cod_orders"] >= 10 and x["ci_low"] > st["account_cod_rto_rate"] for x in st["rows"])
    assert st["csv"].startswith("pincode,") and all(x["pincode"].startswith("600") for x in st["rows"])
    assert "600" in r["proposals"]["audience"]["postal_prefixes"] and "never uploads" in r["proposals"]["audience"]["text"]
    files = shipping.write_outputs(built, r)
    assert Path(files["cod_off_csv"]).exists() and json.loads(Path(files["json"]).read_text(encoding="utf-8"))["connected"]


def test_capi_profit_value_uses_the_region_rate_when_shipping_data_exists(built):
    rates = shipping.capi_rates(built, 0.20)
    assert rates and rates["rates"]["600"] > 0.30 > rates["rates"]["560"]
    cfg = capi.build_config(built)
    assert cfg["rto_by_region"]["rates"] == rates["rates"]
    o = {"order_id": "x", "payment": "cod", "lines": [{"sku": "", "title": "Gold Chain", "quantity": 1, "price": 10300}]}
    chennai = capi.order_profit({**o, "customer": {"zip": "600042"}}, cfg)
    goa = capi.order_profit({**o, "customer": {"zip": "403001"}}, cfg)          # too few orders there: the account rate
    assert chennai["rto_basis"] == "region 600" and chennai["expected_rto"] == pytest.approx(rates["rates"]["600"] * 180, abs=0.01)
    assert goa["rto_basis"] == "account" and goa["expected_rto"] == pytest.approx(0.20 * 180, abs=0.01)
    assert chennai["gross_profit"] < goa["gross_profit"]


def test_rto_switched_off_means_no_region_rate_either(tmp_path):
    root = make_brand(tmp_path / "b", n=300, meta=False)
    with open(root / "inputs" / "cost_assumptions.csv", "a", encoding="utf-8") as f:
        f.write("cod_rto_on,0,on/off,test\n")
    cfg = capi.build_config(root)
    assert cfg["rto_rate_of_cod"] == 0 and cfg["rto_cost"] == 0 and cfg["rto_by_region"] is None
    o = {"order_id": "x", "payment": "cod", "customer": {"zip": "600042"}, "lines": [{"sku": "", "title": "c", "quantity": 1, "price": 10300}]}
    assert capi.order_profit(o, cfg)["expected_rto"] == 0


# ------------------------------------------------------------------ console

def test_empty_state_without_shipping_data(tmp_path):
    root = make_brand(tmp_path / "b", n=50, shipments=False, meta=False)
    r = api.shipping(root)
    assert r["connected"] is False and r["empty"]["title"] == "Connect shipping data to see where orders fail"
    assert {o["id"] for o in r["empty"]["options"]} == {"csv", "shiprocket", "delhivery", "shipstation", "aftership", "store"}
    assert r["empty"]["required"] == ["order_id", "status"] and r["source"]["connected"] is False
    entry = next(e for e in sources.sources(root, conns={"connectors": []})["sources"] if e["id"] == "shipping")
    assert entry["used"] is False and entry["status"] == "unused"


def test_shipping_api_routes_and_sources_entry(built):
    from core.console.router import GET_ROUTES
    assert "shipping" in GET_ROUTES and "shipping/cod_off.csv" in GET_ROUTES
    r = api.shipping(built)
    assert r["connected"] and "csv" not in r["proposals"]["store"] and r["proposals"]["store"]["has_csv"]
    body, ctype, fname = api.shipping_cod_csv(built)
    assert ctype == "text/csv" and body.startswith(b"pincode,") and fname.endswith("_cod_off_pincodes.csv")
    entry = next(e for e in sources.sources(built, conns={"connectors": []})["sources"] if e["id"] == "shipping")
    assert entry["used"] and entry["rows"] == 800 and "main.shipments" in entry["tables"]
    assert any(k["id"] == "shipping" for k in sources.ADD_SPEC["kinds"])


def test_add_a_shipping_source_writes_only_its_section(tmp_path):
    root = make_brand(tmp_path / "b", n=10, shipments=False, meta=False)
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n", encoding="utf-8")
    r = sources.add_source(root, {"kind": "shipping", "route": "shiprocket", "fields": {"via": "api_key"}})
    assert r["saved"] and [e["name"] for e in r["env"]] == ["SHIPROCKET_EMAIL", "SHIPROCKET_PASSWORD"]
    import yaml
    from core.connect import connections
    y = yaml.safe_load((root / "connections.yaml").read_text(encoding="utf-8"))
    assert y["meta"] == {"route": "mcp"} and y["shipping"]["provider"] == "shiprocket" and y["shipping"]["via"] == "api_key"
    assert connections.load(root)["shipping"]["route"] == "aggregator"
    with pytest.raises(ValueError, match="via"):
        sources.add_source(root, {"kind": "shipping", "route": "delhivery", "fields": {"via": "fax"}})
    (root / "connections.yaml").write_text("shipping:\n  route: carrier_pigeon\n", encoding="utf-8")
    with pytest.raises(ValueError, match="shipping.route"):
        connections.load(root)


def test_daily_digest_reaches_the_report_and_the_always_on_message(built):
    from core.act.refresh import summary_md
    from core.alwayson.worker import daily_message
    sh = shipping.for_daily_run(built, date(2026, 11, 28), 2.8)
    assert sh["say"] and sh["tickets"]
    rep = {"brand": "b", "day": "2026-11-28", "dry_run": True, "steps": {"rules": {"ok": True}}, "tickets": [], "shipping": sh}
    assert "Where orders fail after the sale" in summary_md(rep)
    msg = daily_message(rep)
    assert msg != "SILENT" and "Shipping:" in msg and "Tamil Nadu" in msg


def test_shipping_words_are_concepts_in_memory():
    from core.memory.agent_memory import concepts
    assert {"chargeback", "postcode", "shipping", "ndr"} <= concepts("courier NDR on pincode 600042 and a chargeback")


def test_tests_never_write_into_the_real_brand():
    assert not (REPO / "clients" / "brand-01" / "inputs" / "shipments.csv").exists()
