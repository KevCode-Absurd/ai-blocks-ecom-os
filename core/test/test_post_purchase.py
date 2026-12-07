"""Losses after the sale (core/engine/post_purchase.py): each one has its own switch; off is zero in every gross profit
calculation (scripts, warehouse, store_gp, the profit value for Meta) and hidden on the Costs screen, in memory and in
the prompts; the market sets the defaults; a brand with no switch rows behaves exactly as before."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from core import capi
from core.console import access, api
from core.engine import post_purchase as pp
from core.engine.metrics import CostAssumptions, MarginTable, load_cost_assumptions, order_gross_profit
from core.engine.workspace import Workspace, add_gross_profit

REPO = Path(__file__).resolve().parents[2]
BRAND01 = REPO / "clients" / "brand-01"
BASE = {"tax_pct_included_in_price": "3", "shipping_per_order": "100", "gateway_fee_pct_prepaid": "2", "rto_rate_of_cod_pct": "20",
        "rto_cost_per_rto_order": "700", "reverse_shipping_per_return": "350"}
ALL_ON = {"cod_rto_on": "1", "returns_on": "1", "chargebacks_on": "1", "refunds_no_return_on": "1",
          "chargeback_rate_pct_prepaid": "1", "chargeback_fee": "15", "chargeback_goods_lost": "1", "refund_no_return_rate_pct": "0.5",
          "restock_loss_pct": "10"}
ALL_OFF = {"cod_rto_on": "0", "returns_on": "0", "chargebacks_on": "0", "refunds_no_return_on": "0"}


def lines():
    return pd.DataFrame({"order_id": ["A", "B", "C"], "line_id": [1, 1, 1],
                         "order_ts": ["2026-10-01 10:00", "2026-10-02 10:00", "2026-10-03 10:00"], "sku": "S1",
                         "product_group": "Gold", "product_type": "Ring", "quantity": 1, "price": [10300.0, 10300.0, 10300.0],
                         "discount": 0, "payment_mode": ["cod", "prepaid", "prepaid"], "returned": [False, False, True], "refund": 0})


MT = MarginTable(pd.DataFrame({"product_group": ["*"], "product_type": ["*"], "gross_margin_pct": [30]}))


# ------------------------------------------------------------------ the switches

def test_no_switch_rows_keeps_todays_behaviour():
    assert pp.state({}) == {"cod_rto": True, "returns": True, "chargebacks": False, "refunds_no_return": False}
    c = load_cost_assumptions(BASE)
    assert (c.rto_rate_of_cod, c.rto_cost, c.reverse_shipping, c.chargeback_rate, c.refund_no_return_rate) == (0.2, 700, 350, 0, 0)
    assert c.losses == ("cod_rto", "returns") and c.returns_on and c.return_rate is None
    # the same frame, to the paisa, with the default switches written out
    a = add_gross_profit(lines(), "POAS_ESTIMATED", c, MT, None)
    b = add_gross_profit(lines(), "POAS_ESTIMATED", load_cost_assumptions({**BASE, "cod_rto_on": "1", "returns_on": "1",
                                                                           "chargebacks_on": "0", "refunds_no_return_on": "0"}), MT, None)
    pd.testing.assert_frame_equal(a, b)
    # and the numbers are the old formula's: COD order pays the expected RTO, the returned one loses its profit + pickup
    net = 10300 / 1.03
    assert a.order_costs.tolist() == pytest.approx([100 + 0.2 * 700, 100 + 10300 * 0.02, 100 + 10300 * 0.02])
    assert a.returns_loss.tolist() == pytest.approx([0, 0, net * 0.3 + 350])


def test_switched_off_means_zero_everywhere_in_the_line_maths():
    c = load_cost_assumptions({**BASE, **ALL_OFF})
    assert (c.rto_rate_of_cod, c.rto_cost, c.reverse_shipping, c.chargeback_rate, c.refund_no_return_rate, c.returns_on) == (0, 0, 0, 0, 0, False)
    g = add_gross_profit(lines(), "POAS_ESTIMATED", c, MT, None)
    assert g.order_costs.tolist() == pytest.approx([100, 100 + 206, 100 + 206])
    assert g.returns_loss.tolist() == [0, 0, 0]
    o = order_gross_profit(10300, 0.3, True, c)
    assert o["expected_rto"] == o["expected_chargeback"] == o["expected_refund_kept"] == 0


def test_all_on_adds_chargebacks_refunds_kept_and_restock():
    c = load_cost_assumptions({**BASE, **ALL_ON})
    g = add_gross_profit(lines(), "POAS_ESTIMATED", c, MT, None)
    net = 10300 / 1.03
    cb = 0.01 * (15 + net)        # prepaid only, goods lost: fee + the whole sale
    kept = 0.005 * net
    assert g.order_costs.tolist() == pytest.approx([100 + 140 + kept, 100 + 206 + cb + kept, 100 + 206 + cb + kept])
    assert g.returns_loss.iloc[2] == pytest.approx(net * 0.3 + 350 + 0.1 * net * 0.7)   # restock: 10% of product cost
    o = order_gross_profit(10300, 0.3, False, c)
    assert o["expected_chargeback"] == pytest.approx(cb) and o["expected_refund_kept"] == pytest.approx(kept)
    goods_back = load_cost_assumptions({**BASE, **ALL_ON, "chargeback_goods_lost": "0"})
    assert order_gross_profit(10300, 0.3, False, goods_back)["expected_chargeback"] == pytest.approx(0.01 * (15 + net * 0.3))


def test_dated_switches_follow_the_dated_loader():
    from core.engine.metrics import dated_cost_assumptions
    rows = [{"key": k, "value": v, "valid_from": ""} for k, v in BASE.items()] + [{"key": "cod_rto_on", "value": "0", "valid_from": ""},
                                                                                  {"key": "rto_rate_of_cod_pct", "value": "30", "valid_from": "2026-11-01"}]
    periods = dated_cost_assumptions(rows)
    assert all(p.rto_rate_of_cod == 0 and not p.on("cod_rto") for _, p in periods)


# ------------------------------------------------------------------ defaults by market

def test_market_defaults():
    assert pp.market_defaults("india_cod_heavy") == {"cod_rto": True, "returns": True, "chargebacks": False, "refunds_no_return": False}
    assert pp.market_defaults("india_prepaid", 18)["cod_rto"] and not pp.market_defaults("india_prepaid", 0)["cod_rto"]
    assert pp.market_defaults("india_prepaid", None)["cod_rto"]                       # not known: counted, as before
    g = pp.market_defaults("global_prepaid")
    assert g == {"cod_rto": False, "returns": True, "chargebacks": True, "refunds_no_return": False}
    rows = {r["key"]: r for r in pp.rows_for("global_prepaid", None, {}, "USD")}
    assert rows["cod_rto_on"]["value"] == "0" and rows["chargebacks_on"]["value"] == "1"
    assert rows["chargeback_rate_pct_prepaid"]["value"] == "0.6" and rows["chargeback_rate_pct_prepaid"]["basis"].startswith("Assumption")
    assert rows["chargeback_fee"]["unit"] == "USD" and "rto_rate_of_cod_pct" not in rows
    assert "rto_rate_of_cod_pct" not in {r["key"] for r in pp.rows_for("india_cod_heavy", None, {"rto_rate_of_cod_pct": "25"})}


def test_words_for_prompts_never_name_a_cost_that_is_off():
    us = pp.words({"cod_rto_on": "0", "chargebacks_on": "1", "chargeback_rate_pct_prepaid": "0.6"})
    assert "chargebacks (0.6% of prepaid orders)" in us and "never count or mention them" in us
    assert us.index("COD orders that come back") > us.index("Switched off")
    india = pp.words({"rto_rate_of_cod_pct": "20"})
    assert "COD orders that come back undelivered (RTO) (20% of COD orders)" in india and india.index("chargebacks") > india.index("Switched off")


# ------------------------------------------------------------------ store_gp from aggregates, and the profit value

def _agg_brand(tmp_path: Path, extra: dict) -> Path:
    root = tmp_path / "brand-agg"
    (root / "inputs").mkdir(parents=True)
    pd.DataFrame({"month": ["2026-09", "2026-10"], "sales": [1_030_000, 2_060_000], "orders": [100, 200], "items": [100, 200],
                  "return_items": [5, 10], "refunds": [51_500, 103_000], "cod_share_pct": [40, 40]}).to_csv(root / "inputs" / "store_monthly.csv", index=False)
    pd.DataFrame({"product_group": ["*"], "product_type": ["*"], "gross_margin_pct": [30]}).to_csv(root / "inputs" / "category_margins.csv", index=False)
    pd.DataFrame([{"key": k, "value": v, "unit": "", "basis": "test"} for k, v in {**BASE, **extra}.items()]) \
        .to_csv(root / "inputs" / "cost_assumptions.csv", index=False)
    return root


def test_store_gp_from_aggregates_drops_each_loss_that_is_off(tmp_path):
    from core.engine.store_gp import monthly_gp
    base = monthly_gp(Workspace(_agg_brand(tmp_path / "a", {})))
    off = monthly_gp(Workspace(_agg_brand(tmp_path / "b", ALL_OFF)))
    on = monthly_gp(Workspace(_agg_brand(tmp_path / "c", ALL_ON)))
    assert base.rto.tolist() == pytest.approx([100 * 0.4 * 0.2 * 700, 200 * 0.4 * 0.2 * 700]) and (base.chargebacks == 0).all()
    assert (off.rto == 0).all() and (off.refund_loss == 0).all() and (off.chargebacks == 0).all()
    assert off.gp.tolist() == pytest.approx((base.gp + base.rto + base.refund_loss).tolist())
    assert (on.chargebacks > 0).all() and (on.refunds_kept > 0).all() and (on.gp < base.gp).all()


def test_capi_config_and_profit_follow_the_switches(tmp_path):
    root = _agg_brand(tmp_path, ALL_OFF)
    cfg = capi.build_config(root)
    assert cfg["rto_rate_of_cod"] == cfg["rto_cost"] == cfg["return_rate"] == cfg["reverse_shipping"] == 0 and cfg["losses"] == []
    root2 = _agg_brand(tmp_path / "x", {"cod_rto_on": "0", "chargebacks_on": "1", "chargeback_rate_pct_prepaid": "0.6",
                                        "chargeback_fee": "15", "refunds_no_return_on": "1", "refund_no_return_rate_pct": "0.5"})
    c2 = capi.build_config(root2)
    assert c2["chargeback_rate"] == 0.006 and c2["refund_no_return_rate"] == 0.005 and c2["return_rate"] == 0.05
    # the same numbers the worker's JavaScript test asserts (workers/profit-capi-worker/test/parity.test.mjs)
    F = REPO / "workers/profit-capi-worker/test/fixtures"
    cfg_f = json.loads((F / "config.json").read_text(encoding="utf-8"))
    orders = json.loads((F / "orders.json").read_text(encoding="utf-8"))
    p = capi.order_profit(orders[0], {**cfg_f, "chargeback_rate": 0.006, "chargeback_fee": 15, "refund_no_return_rate": 0.005})
    assert p["expected_chargeback"] == 150.09 and p["expected_refund_kept"] == 125.0
    assert "expected_chargeback" not in capi.order_profit(orders[0], cfg_f)     # switched off: no key, same payload as before


# ------------------------------------------------------------------ memory and the console

def test_memory_drops_the_rto_fact_and_question_when_rto_is_off(tmp_path):
    from core.memory import agent_memory as am
    root = _agg_brand(tmp_path, {})
    (root / "brand_brain.json").write_text(json.dumps({"economics": {"cod_rto_pct": 20, "target_roas": 5}}), encoding="utf-8")
    assert "cod_rto_pct" in {f["value"]["metric"] for f in am._brain_facts(root)}
    with open(root / "inputs" / "cost_assumptions.csv", "a", encoding="utf-8") as f:
        f.write("cod_rto_on,0,on/off,test\n")
    assert "cod_rto_pct" not in {f["value"]["metric"] for f in am._brain_facts(root)}
    assert "target_roas" in {f["value"]["metric"] for f in am._brain_facts(root)}


def test_console_switches_numbers_and_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "rebuild", lambda r: {"ok": True, "rebuild": "skipped in test"})
    root = _agg_brand(tmp_path, {})
    v = api.costs(root)
    assert "rto_rate_of_cod_pct" not in {a["key"] for a in v["assumptions"]}        # it lives in the losses card now
    loss = {x["id"]: x for x in v["post_purchase"]["losses"]}
    assert loss["cod_rto"]["on"] and not loss["chargebacks"]["on"] and loss["cod_rto"]["fields"][0]["value"] == 20
    api.edit_post_purchase(root, {"loss": "cod_rto", "on": False}, "owner")
    api.edit_post_purchase(root, {"loss": "chargebacks", "on": True}, "owner")
    rows = pd.read_csv(root / "inputs" / "cost_assumptions.csv", dtype=str, keep_default_na=False)
    assert rows[rows.key == "cod_rto_on"].value.tolist() == ["0"] and "chargeback_rate_pct_prepaid" in set(rows.key)
    v = api.costs(root)
    loss = {x["id"]: x for x in v["post_purchase"]["losses"]}
    assert not loss["cod_rto"]["on"] and loss["chargebacks"]["on"] and "COD orders" in v["post_purchase"]["words"].split("Switched off")[1]
    with pytest.raises(ValueError, match="reason"):
        api.edit_post_purchase(root, {"loss": "chargebacks", "values": {"chargeback_fee": 20}, "from": "2025-01-01"}, "owner")
    with pytest.raises(ValueError, match="not one of"):
        api.edit_post_purchase(root, {"loss": "chargebacks", "values": {"rto_cost_per_rto_order": 1}}, "owner")
    api.edit_post_purchase(root, {"loss": "chargebacks", "values": {"chargeback_fee": 20}}, "owner")
    assert load_cost_assumptions(root / "inputs" / "cost_assumptions.csv").chargeback_fee == 20
    api.edit_post_purchase(root, {"defaults": "india_cod_heavy"}, "owner")
    assert pp.state(pp.for_brand(root)) == pp.market_defaults("india_cod_heavy")
    log = [json.loads(x) for x in (root / "inputs" / "cost_edits.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {x["what"] for x in log} == {"loss_switch", "assumption"} and all(x["by"] == "owner" for x in log)
    assert access.POST_ROLES["costs/post_purchase"][0] == "editor"
    assert access.needed("costs/post_purchase", {}, access.load(root)) == "editor"


def test_setup_writes_the_markets_losses_and_never_overwrites_the_owner(tmp_path):
    from core.pack import setup
    ws = tmp_path / "brand-us"
    (ws / "inputs").mkdir(parents=True)
    (ws / "workspace.yaml").write_text("name: US brand\n", encoding="utf-8")
    setup.set_losses(ws, "global_prepaid", None, "USD")
    st = pp.state(pp.for_brand(ws))
    assert st == pp.market_defaults("global_prepaid") and load_cost_assumptions(ws / "inputs" / "cost_assumptions.csv").rto_rate_of_cod == 0
    assert "market: global_prepaid" in (ws / "workspace.yaml").read_text(encoding="utf-8")
    assert setup.set_losses(ws, "india_cod_heavy") == {"kept": True} and pp.state(pp.for_brand(ws)) == st
    steps = {s["id"]: s for s in setup.checklist(ws)["steps"]}
    assert steps["losses"]["status"] == "done" and steps["losses"]["optional"] and steps["shipping"]["status"] == "todo"
    with pytest.raises(ValueError):
        setup.set_losses(tmp_path / "x", "mars")


def test_prompts_carry_the_brands_losses(tmp_path):
    from core.runtime.agent import losses_note
    root = _agg_brand(tmp_path, {"cod_rto_on": "0", "chargebacks_on": "1"})
    note = losses_note(type("C", (), {"ws": Workspace(root)})())
    assert "Losses after the sale" in note and "chargebacks" in note.split("Switched off")[0]
    assert losses_note(object()) == ""


# ------------------------------------------------------------------ brand-01: the numbers do not move

def test_brand01_keeps_cod_rto_at_5pct_and_its_gross_profit():   # owner set 20% -> 5% on 28 Nov
    if not (BRAND01 / "inputs" / "cost_assumptions.csv").exists():
        return
    rows = pp.for_brand(BRAND01)
    assert not pp.has_switches(rows) or pp.state(rows) == pp.state({}), "brand-01 should keep today's switches"
    c = load_cost_assumptions(BRAND01 / "inputs" / "cost_assumptions.csv")
    assert c.on("cod_rto") and c.rto_rate_of_cod == 0.05 and c.losses == ("cod_rto", "returns")
    ws = Workspace(BRAND01)
    g, _ = ws.lines_with_gp()
    explicit = {**rows, "cod_rto_on": "1", "returns_on": "1", "chargebacks_on": "0", "refunds_no_return_on": "0"}
    g2 = add_gross_profit(ws.order_lines()[0], ws.margin_mode(), load_cost_assumptions(explicit), ws.margins(),
                          pd.read_csv(ws.inputs / "sku_cogs.csv") if ws.margin_mode() == "POAS_EXACT" else None, [],
                          __import__("core.engine.cost_index", fromlist=["CostIndex"]).CostIndex.load(BRAND01),
                          ws.csv("inputs/sales_calendar.csv"))
    assert round(float(g.gross_profit.sum()), 2) == round(float(g2.gross_profit.sum()), 2)
    assert isinstance(c, CostAssumptions)
