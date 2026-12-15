"""Founder mode console routes (docs/founder-mode/PRD.md ticket F4): gating, the report contract, settings and recipes."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from core.console import desk_routes, founder_routes

FIXTURE = Path(__file__).with_name("fixtures") / "founder_report_sample.json"
REPO = Path(__file__).resolve().parents[2]

FOUNDER_YAML = """\
# Founder mode settings for this brand.
founder_mode: true
currency: INR

pricing:
  # (owner) prepaid buyers always got a discount
  prepaid_discount_per_order: 299
  cod_extra_fee: 0

payment_gateway:
  name: Gateway
  fee_pct: 0.02                   # standard rate; edit if your plan differs

returns:
  lookback_days: 120
  fallback_rto_rate: {cod: 0.12, prepaid: 0.03}

cogs:
  source: inputs/bom.csv
  recipes: inputs/sku_recipe.csv
  part_order_packaging: 20        # packaging for an order of loose parts

opex_monthly:
  # Fixed costs per month.
  employees: 0
  software: 0                     # store plan, apps
  rent_and_utilities: 0
  professional_fees: 0
  other: 0

marketing_other:
  # Non-Meta marketing.
  - {date: '2026-11-15', channel: influencer, item: 'Two creators', amount: 8000, gst_included: false}

capital:
  founder_equity_in: null         # null = derived
  loans:
    - {name: 'Family loan', amount: 12000, date: '2026-08-14'}
  opening_cash: 0
"""

BOM = """component,unit,unit_cost,pieces_per_kit,kit_line_cost,valid_from,source
corner_guard,piece,5,12,60,2026-08-24,sheet
door_stop,piece,20,4,80,2026-08-24,sheet
kit_packaging,set,40,1,40,2026-08-24,sheet
"""

RECIPE = """product_match,component,qty_per_unit,note
Starter Kit,corner_guard,12,full kit
Starter Kit,door_stop,4,
Starter Kit,kit_packaging,1,
Corner Guards (Set of 4),corner_guard,4,set of 4
Free Gift,none,0,free add-on
"""


@pytest.fixture
def brand(tmp_path, monkeypatch):
    b = tmp_path / "clients" / "brand-01"
    (b / "inputs").mkdir(parents=True)
    (b / "founder.yaml").write_text(FOUNDER_YAML, encoding="utf-8")
    (b / "inputs" / "bom.csv").write_text(BOM, encoding="utf-8")
    (b / "inputs" / "sku_recipe.csv").write_text(RECIPE, encoding="utf-8")
    monkeypatch.setenv("FOUNDER_FIXTURE", str(FIXTURE))
    founder_routes.clear_cache()
    yield b
    founder_routes.clear_cache()


def _get(root, path, q=None, nomoney=False):
    return desk_routes.handle_get(root, path, q or {}, {"by": "owner", "nomoney": nomoney})


def _post(root, path, body):
    return desk_routes.handle_post(root, path, body, {"by": "owner", "nomoney": False})


def test_routes_are_registered():
    desk_routes.load()
    for p in ("desk/founder", "desk/founder/cogs", "desk/founder/settings"):
        assert p in desk_routes.GET
    for p, role in (("desk/founder/settings", "owner"), ("desk/founder/recipe", "owner"), ("desk/founder/cogs/price", "viewer")):
        assert desk_routes.POST[p]["role"] == role
    assert desk_routes.POST["desk/founder/settings"]["write"] and desk_routes.POST["desk/founder/recipe"]["write"]
    assert getattr(desk_routes.GET["desk/founder"], "nocache", False)


def test_off_without_founder_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("FOUNDER_FIXTURE", str(FIXTURE))
    b = tmp_path / "plain"
    b.mkdir()
    r = _get(b, "desk/founder")
    assert r["enabled"] is False and "founder.yaml" in r["why"]
    assert _get(b, "desk/founder/cogs")["enabled"] is False
    assert founder_routes.founder_on(b) is False
    with pytest.raises(ValueError):
        _post(b, "desk/founder/settings", {"pricing": {"prepaid_discount_per_order": 1}})


def test_off_when_the_flag_is_false(brand):
    (brand / "founder.yaml").write_text("founder_mode: false\n", encoding="utf-8")
    assert founder_routes.founder_on(brand) is False
    assert _get(brand, "desk/founder")["enabled"] is False


def test_brand_carries_the_flag(brand, tmp_path):
    from core.console import api
    assert api.brand(brand)["founder_mode"] is True
    other = tmp_path / "clients" / "brand-02"
    other.mkdir()
    assert api.brand(other)["founder_mode"] is False


def test_report_from_fixture_matches_the_contract(brand):
    r = _get(brand, "desk/founder")
    assert r["enabled"] is True
    for k in ("brand", "currency", "as_of", "range", "sources", "assumptions", "headline", "income_statement", "gst",
              "cash_flow", "balance_sheet", "unit_economics", "orders", "shipping", "cogs", "warnings"):
        assert k in r, k
    for k in ("net_revenue", "gross_profit", "contribution_after_marketing", "net_income", "orders_real", "orders_excluded",
              "rto_rate", "meta_spend", "cac_meta", "breakeven_roas", "cash", "estimate_share"):
        assert k in r["headline"], k
    inc = r["income_statement"]
    for ln in inc["lines"]:
        assert {"key", "label", "values", "total", "basis", "level", "kind", "pct_of_net_revenue"} <= set(ln)
        assert ln["basis"] in ("fact", "estimate", "owner") and ln["kind"] in ("revenue", "cost", "subtotal")
        assert set(ln["values"]) == set(inc["months"])
    assert abs(r["balance_sheet"]["check"]) < 0.01
    assert {l["key"] for l in r["gst"]["lines"]} >= {"output_gst", "itc_ads", "itc_cogs", "itc_shipping", "itc_gateway", "net_payable"}
    assert set(r["unit_economics"]["by_mode"]) == {"prepaid", "cod", "all"}
    o = r["orders"][0]
    assert {"order", "date", "mode", "status", "outcome", "products", "collected", "net_revenue", "cogs", "shipping",
            "shipping_basis", "gateway", "p_rto", "contribution", "state", "zone", "courier", "excluded"} <= set(o)
    # the fixture is a made-up brand: no client folder's name is in it
    text = FIXTURE.read_text(encoding="utf-8").lower()
    for d in (REPO / "clients").glob("*"):
        if d.is_dir() and d.name not in ("example-brand",):
            assert d.name.split("-")[0] not in text


def test_report_is_cached_until_an_input_changes(brand, monkeypatch):
    calls = []
    real = founder_routes._engine_report
    monkeypatch.setattr(founder_routes, "_engine_report", lambda *a: calls.append(a) or real(*a))
    _get(brand, "desk/founder")
    _get(brand, "desk/founder")
    assert len(calls) == 1
    import os
    import time
    p = brand / "inputs" / "bom.csv"
    os.utime(p, (time.time() + 5, time.time() + 5))
    _get(brand, "desk/founder")
    assert len(calls) == 2
    _get(brand, "desk/founder", {"start": "2026-10-01", "end": "2026-10-31"})
    assert len(calls) == 3
    with pytest.raises(ValueError):
        _get(brand, "desk/founder", {"start": "October"})


def test_engine_missing_says_why(brand, monkeypatch):
    monkeypatch.delenv("FOUNDER_FIXTURE")
    monkeypatch.setattr(founder_routes, "_engine_report", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    r = _get(brand, "desk/founder")
    assert r["enabled"] is False and "boom" in r["why"]


def test_money_hidden_people_get_nothing(brand):
    assert _get(brand, "desk/founder", nomoney=True)["enabled"] is False


def test_settings_whitelist_refuses_unknown_keys(brand):
    before = (brand / "founder.yaml").read_text(encoding="utf-8")
    for bad in ({"founder_mode": False}, {"gst": {"rate": 0}}, {"pricing": {"cod_extra_fee": 5}},
                {"opex_monthly": {"yacht": 5}}, {"exclude": {"order_names": []}}):
        with pytest.raises(ValueError):
            _post(brand, "desk/founder/settings", bad)
    for bad in ({"payment_gateway": {"fee_pct": 2}}, {"opex_monthly": {"software": -1}},
                {"returns": {"fallback_rto_rate": {"cod": 0.1, "upi": 0.2}}},
                {"marketing_other": [{"date": "soon", "item": "x", "amount": 1}]}):
        with pytest.raises(ValueError):
            _post(brand, "desk/founder/settings", bad)
    assert (brand / "founder.yaml").read_text(encoding="utf-8") == before
    assert not (brand / "founder.yaml.bak").exists()


def test_settings_save_keeps_comments_and_writes_a_backup(brand):
    before = (brand / "founder.yaml").read_text(encoding="utf-8")
    r = _post(brand, "desk/founder/settings", {
        "opex_monthly": {"software": 2450, "employees": 15000},
        "pricing": {"prepaid_discount_per_order": 249},
        "payment_gateway": {"fee_pct": 0.018},
        "returns": {"fallback_rto_rate": {"cod": 0.15}},
        "marketing_other": [{"date": "2026-11-15", "channel": "influencer", "item": "Two creators", "amount": 8000},
                            {"date": "2026-11-28", "channel": "events", "item": "Pop-up stall", "amount": 3500, "gst_included": True}],
        "capital": {"founder_equity_in": 50000, "loans": []},
    })
    assert r["ok"] and r["comments_kept"]
    assert (brand / "founder.yaml.bak").read_text(encoding="utf-8") == before
    text = (brand / "founder.yaml").read_text(encoding="utf-8")
    assert "# store plan, apps" in text and "# standard rate; edit if your plan differs" in text and "# Non-Meta marketing." in text
    d = yaml.safe_load(text)
    assert d["opex_monthly"] == {"employees": 15000, "software": 2450, "rent_and_utilities": 0, "professional_fees": 0, "other": 0}
    assert d["pricing"] == {"prepaid_discount_per_order": 249, "cod_extra_fee": 0}
    assert d["payment_gateway"]["fee_pct"] == 0.018 and d["payment_gateway"]["name"] == "Gateway"
    assert d["returns"]["fallback_rto_rate"] == {"cod": 0.15, "prepaid": 0.03} and d["returns"]["lookback_days"] == 120
    assert [x["item"] for x in d["marketing_other"]] == ["Two creators", "Pop-up stall"]
    assert d["marketing_other"][1]["date"] == "2026-11-28" and d["marketing_other"][1]["gst_included"] is True
    assert d["capital"] == {"founder_equity_in": 50000, "loans": [], "opening_cash": 0}
    assert d["founder_mode"] is True and d["cogs"]["part_order_packaging"] == 20
    view = _get(brand, "desk/founder/settings")["settings"]
    assert view["opex_monthly.software"] == 2450 and view["capital.founder_equity_in"] == 50000


def test_settings_platform_fee_and_courier_gst_reading(brand):
    with pytest.raises(ValueError):
        _post(brand, "desk/founder/settings", {"gst": {"shipping_rates_include_gst": "yes"}})
    with pytest.raises(ValueError):
        _post(brand, "desk/founder/settings", {"platform_fee": {"fee_pct": 3}})
    r = _post(brand, "desk/founder/settings", {"platform_fee": {"fee_pct": 0.02}, "gst": {"shipping_rates_include_gst": True}})
    assert r["ok"] and set(r["changed"]) == {"platform_fee.fee_pct", "gst.shipping_rates_include_gst"}
    d = yaml.safe_load((brand / "founder.yaml").read_text(encoding="utf-8"))
    assert d["platform_fee"]["fee_pct"] == 0.02 and d["gst"]["shipping_rates_include_gst"] is True
    view = _get(brand, "desk/founder/settings")["settings"]
    assert view["platform_fee.fee_pct"] == 0.02 and view["gst.shipping_rates_include_gst"] is True


def test_cogs_tables_and_price_an_order(brand):
    c = _get(brand, "desk/founder/cogs")
    assert c["enabled"] and c["kit_cost"] == 180 and c["editable"]
    by = {r["product"]: r for r in c["recipes"]}
    assert by["Starter Kit"]["unit_cogs"] == 180 and by["Corner Guards (Set of 4)"]["unit_cogs"] == 20
    assert by["Free Gift"]["unit_cogs"] == 0
    r = _post(brand, "desk/founder/cogs/price", {"items": [{"product": "Starter Kit", "qty": 2}, {"product": "Corner Guards (Set of 4)", "qty": 1}]})
    assert r["total"] == 380 and len(r["lines"]) == 2           # the kit carries its own packaging
    r = _post(brand, "desk/founder/cogs/price", {"items": [{"product": "Corner Guards (Set of 4)", "qty": 3}]})
    assert r["total"] == 80 and r["lines"][-1]["product"].startswith("Packaging")   # loose parts: +20 packaging
    for bad in ({"items": []}, {"items": [{"product": "Nope", "qty": 1}]}, {"items": [{"product": "Starter Kit", "qty": 0}]}):
        with pytest.raises(ValueError):
            _post(brand, "desk/founder/cogs/price", bad)


def test_recipe_write_replaces_one_product(brand):
    r = _post(brand, "desk/founder/recipe", {"product": "Starter Kit", "components": [
        {"component": "corner_guard", "qty": 8}, {"component": "door_stop", "qty": 4}, {"component": "kit_packaging", "qty": 1}]})
    assert r["ok"] and r["recipe"]["unit_cogs"] == 160
    rows = (brand / "inputs" / "sku_recipe.csv").read_text(encoding="utf-8").splitlines()
    assert rows[0] == "product_match,component,qty_per_unit,note"
    assert rows[1] == "Starter Kit,corner_guard,8,full kit"           # the note is kept
    assert sum(1 for x in rows if x.startswith("Starter Kit,")) == 3
    assert any(x.startswith("Corner Guards (Set of 4),corner_guard,4") for x in rows)
    assert (brand / "inputs" / "sku_recipe.csv.bak").exists()
    with pytest.raises(ValueError):
        _post(brand, "desk/founder/recipe", {"product": "Starter Kit", "components": [{"component": "unobtainium", "qty": 1}]})
    with pytest.raises(ValueError):
        _post(brand, "desk/founder/recipe", {"product": "Starter Kit", "components": [{"component": "door_stop", "qty": -1}]})
    _post(brand, "desk/founder/recipe", {"product": "New Bundle", "components": [{"component": "door_stop", "qty": 2}]})
    assert _get(brand, "desk/founder/cogs")["recipes"][-1] == {**_get(brand, "desk/founder/cogs")["recipes"][-1], "product": "New Bundle", "unit_cogs": 40}


def test_real_engine_reports_for_each_founder_brand(monkeypatch):
    """Every brand on this machine with founder mode on gets a report the console can draw."""
    monkeypatch.delenv("FOUNDER_FIXTURE", raising=False)
    founder_routes.clear_cache()
    brands = [d for d in (REPO / "clients").glob("*") if (d / "founder.yaml").is_file() and founder_routes.founder_on(d)]
    if not brands:
        return
    for b in brands:
        r = founder_routes.build_report(b)
        assert r.get("enabled") is True, r.get("why")
        for k in ("headline", "income_statement", "balance_sheet", "unit_economics", "orders", "cogs", "break_even"):
            assert k in r, k
        assert abs(r["balance_sheet"]["check"]) < 0.05
        rec = (r.get("shipping") or {}).get("reconciliation") or {}
        if rec.get("available"):
            assert abs(rec["difference"]) < 0.05
        json.dumps(r, default=str)


def test_screens_asking_together_share_one_build(brand, monkeypatch):
    import threading
    import time
    calls = []
    real = founder_routes._engine_report

    def slow(*a):
        calls.append(a)
        time.sleep(0.4)   # a large store's report takes a minute; the overview and Meta screens ask at once
        return real(*a)

    monkeypatch.setattr(founder_routes, "_engine_report", slow)
    out = []
    ts = [threading.Thread(target=lambda: out.append(founder_routes.build_report(brand, "2026-11-01", "2026-11-30")))
          for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1 and len(out) == 3 and all(o is out[0] for o in out)


def test_report_cache_stops_at_an_order_budget_and_keeps_the_newest(brand, monkeypatch):
    """A big store's report holds every order in its range; many date ranges of it must not pile up in memory."""
    monkeypatch.setattr(founder_routes, "_CACHE_ORDERS", 100)
    monkeypatch.setattr(founder_routes, "_engine_report",
                        lambda root, start, end: {"orders": [{"order": i} for i in range(60)], "start": start})
    founder_routes.build_report(brand, "2026-10-01", "2026-10-31")
    founder_routes.build_report(brand, "2026-11-01", "2026-11-30")   # 120 orders in all: the October one goes
    assert [k[1] for k in founder_routes._CACHE] == ["2026-11-01"]
    monkeypatch.setattr(founder_routes, "_engine_report",
                        lambda root, start, end: {"orders": [{"order": i} for i in range(500)], "start": start})
    founder_routes.build_report(brand, "2026-01-01", "2026-12-31")   # over the budget alone: still kept, as the newest
    assert [k[1] for k in founder_routes._CACHE] == ["2026-01-01"]


def test_report_cache_evicts_the_least_recently_used(brand, monkeypatch):
    monkeypatch.setattr(founder_routes, "_CACHE_MAX", 2)
    monkeypatch.setattr(founder_routes, "_engine_report", lambda root, start, end: {"orders": [], "start": start})
    founder_routes.build_report(brand, "2026-09-01", "2026-09-30")
    founder_routes.build_report(brand, "2026-10-01", "2026-10-31")
    founder_routes.build_report(brand, "2026-09-01", "2026-09-30")   # a hit: September is now the most recent
    founder_routes.build_report(brand, "2026-11-01", "2026-11-30")
    assert sorted(k[1] for k in founder_routes._CACHE) == ["2026-09-01", "2026-11-01"]


def test_report_cache_drops_reports_on_old_data(brand, monkeypatch):
    import os
    import time
    monkeypatch.setattr(founder_routes, "_engine_report", lambda root, start, end: {"orders": [], "start": start})
    founder_routes.build_report(brand, "2026-09-01", "2026-09-30")
    founder_routes.build_report(brand, "2026-10-01", "2026-10-31")
    p = brand / "inputs" / "bom.csv"
    os.utime(p, (time.time() + 5, time.time() + 5))
    founder_routes.build_report(brand, "2026-10-01", "2026-10-31")
    assert [k[1] for k in founder_routes._CACHE] == ["2026-10-01"]


def test_prewarm_can_run_in_the_callers_thread(brand, monkeypatch):
    seen = []
    monkeypatch.setattr(founder_routes, "founder_on", lambda root: True, raising=False)
    monkeypatch.setattr(founder_routes, "build_report", lambda root, frm, to: seen.append((frm, to)))
    founder_routes.prewarm(brand, wait=True)
    assert len(seen) == 1   # done before prewarm returned: no thread


def test_prewarm_builds_the_range_the_console_opens_on(brand):
    from datetime import date
    today = date(2026, 12, 9)
    assert founder_routes._opening_range(brand, today) == ("2026-12-08", "2026-12-08")
    (brand / "workspace.yaml").write_text("demo: true", encoding="utf-8")
    assert founder_routes._opening_range(brand, today) == ("2026-12-02", "2026-12-08")


def test_the_town_app_warms_its_overview_window(brand, monkeypatch):
    seen = []
    monkeypatch.setattr(founder_routes, "founder_on", lambda root: True, raising=False)
    monkeypatch.setattr(founder_routes, "build_report", lambda root, frm, to: seen.append((frm, to)))
    monkeypatch.setattr(founder_routes, "_town_range", lambda root: ("2026-11-03", "2026-12-02"))
    monkeypatch.setenv("AIB_DESKTOP_VARIANT", "town")
    founder_routes.prewarm(brand, wait=True)
    monkeypatch.setenv("AIB_DESKTOP_VARIANT", "os")
    founder_routes.prewarm(brand, wait=True)
    assert seen[0] == ("2026-11-03", "2026-12-02") and seen[1] == founder_routes._opening_range(brand)


def test_builds_take_turns(brand, monkeypatch):
    import threading
    import time
    live, most = [0], [0]

    def slow(root, start, end):
        live[0] += 1
        most[0] = max(most[0], live[0])
        time.sleep(0.2)
        live[0] -= 1
        return {"enabled": True, "orders": []}

    monkeypatch.setattr(founder_routes, "_engine_report", slow)
    founder_routes.clear_cache()
    ts = [threading.Thread(target=founder_routes.build_report, args=(brand, f"2026-10-0{i}", f"2026-10-0{i}")) for i in (1, 2, 3)]
    for x in ts:
        x.start()
    for x in ts:
        x.join()
    assert most[0] == 1


def _big_fixture(tmp_path, n):
    """The sample report with n made-up orders, newest first, every fifth a test order."""
    rep = json.loads(FIXTURE.read_text(encoding="utf-8"))
    base = rep["orders"][0]
    orders = []
    for i in range(n):
        day = (date(2026, 12, 31) - timedelta(days=i // 10)).isoformat()
        orders.append({**base, "order": f"#{100000 - i}", "date": day, "mode": "cod" if i % 3 == 0 else "prepaid",
                       "outcome": ("delivered", "rto", "open", "returned")[i % 4], "excluded": i % 5 == 0,
                       "products": "Night Cream × 1" if i % 7 == 0 else "Day Serum × 2", "state": "Texas",
                       "net_revenue": float(i % 50), "contribution": float(i % 50) - 10})
    rep["orders"] = orders
    p = tmp_path / "big_report.json"
    p.write_text(json.dumps(rep), encoding="utf-8")
    return p, orders


def test_the_report_answer_carries_only_the_newest_orders(brand, tmp_path, monkeypatch):
    p, orders = _big_fixture(tmp_path, founder_routes.ORDERS_SHOWN + 501)
    monkeypatch.setenv("FOUNDER_FIXTURE", str(p))
    founder_routes.clear_cache()
    r = _get(brand, "desk/founder")
    assert len(r["orders"]) == founder_routes.ORDERS_SHOWN
    assert r["orders_total"] == len(orders) and r["orders_capped"] is True
    assert r["orders"][0]["order"] == orders[0]["order"]   # newest first, as the engine sorts them
    # the cached report keeps every order (the Excel export and the numbers engine read it)
    assert len(founder_routes.build_report(brand)["orders"]) == len(orders)
    assert len(json.dumps(r)) < len(json.dumps(founder_routes.build_report(brand)))


def test_a_small_report_is_not_capped(brand):
    r = _get(brand, "desk/founder")
    assert r["orders_capped"] is False and r["orders_total"] == len(r["orders"])


def test_orders_route_filters_sorts_pages_and_totals_the_whole_range(brand, tmp_path, monkeypatch):
    p, orders = _big_fixture(tmp_path, founder_routes.ORDERS_SHOWN + 501)
    monkeypatch.setenv("FOUNDER_FIXTURE", str(p))
    founder_routes.clear_cache()
    r = _get(brand, "desk/founder/orders")
    real = [o for o in orders if not o["excluded"]]
    assert r["enabled"] is True and r["total"] == len(real) and len(r["orders"]) == 200
    assert r["sum"]["net_revenue"] == round(sum(o["net_revenue"] for o in real), 2)
    assert r["sum"]["contribution"] == round(sum(o["contribution"] for o in real), 2)
    # the last page reaches past the first ORDERS_SHOWN
    last = _get(brand, "desk/founder/orders", {"offset": str(r["total"] - 5), "limit": "50"})
    assert [o["order"] for o in last["orders"]] == [o["order"] for o in real[-5:]]
    # filters as the Orders view has them: rto takes returned too; a search over products; test orders on request
    cod_rto = _get(brand, "desk/founder/orders", {"mode": "cod", "outcome": "rto", "limit": "1000"})
    want = [o for o in real if o["mode"] == "cod" and o["outcome"] in ("rto", "returned")]
    assert cod_rto["total"] == len(want)
    night = _get(brand, "desk/founder/orders", {"q": "NIGHT", "excluded": "1"})
    assert night["total"] == sum(1 for o in orders if "Night" in o["products"])
    # sort by a money column, both ways
    up = _get(brand, "desk/founder/orders", {"sort": "net_revenue", "dir": "asc", "limit": "1000"})["orders"]
    assert [o["net_revenue"] for o in up] == sorted(o["net_revenue"] for o in up) and up[0]["net_revenue"] == 1   # 0 is only on test orders
    down = _get(brand, "desk/founder/orders", {"sort": "net_revenue", "dir": "desc", "limit": "5"})["orders"]
    assert down[0]["net_revenue"] == 49
    assert len(_get(brand, "desk/founder/orders", {"limit": "99999"})["orders"]) == founder_routes.ORDERS_PAGE_MAX


def test_orders_route_refuses_bad_args_and_hides_money(brand):
    for q in ({"mode": "card"}, {"outcome": "lost"}, {"sort": "__class__"}, {"offset": "x"}, {"start": "yesterday"}):
        with pytest.raises(ValueError):
            _get(brand, "desk/founder/orders", q)
    assert _get(brand, "desk/founder/orders", nomoney=True)["enabled"] is False
    desk_routes.load()
    assert "desk/founder/orders" in desk_routes.GET and getattr(desk_routes.GET["desk/founder/orders"], "nocache", False)
