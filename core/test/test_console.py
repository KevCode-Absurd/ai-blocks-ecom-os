"""Console rules: a cost edit applies from its date (past orders keep their cost), a restatement needs a reason,
a rejection needs a reason, and every edit is logged."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from core.console import api
from core.engine.metrics import dated_cost_assumptions, load_cost_assumptions
from core.engine.workspace import add_gross_profit


def _lines():
    return pd.DataFrame({"order_id": ["A", "B"], "line_id": [1, 1], "order_ts": ["2026-10-01 10:00", "2026-11-20 10:00"],
                         "sku": ["S1", "S1"], "product_group": "Gold", "product_type": "Ring", "quantity": 1,
                         "price": [10300.0, 10300.0], "discount": 0, "payment_mode": "prepaid", "returned": False, "refund": 0})


def test_a_cost_edit_changes_only_orders_from_its_date():
    c = load_cost_assumptions({"tax_pct_included_in_price": 3})
    base = pd.DataFrame({"sku": ["S1"], "unit_cogs": [6000.0], "valid_from": ["2026-11-25"], "cogs_source": ["csv"]})
    edit = pd.DataFrame({"sku": ["S1"], "unit_cogs": [8000.0], "valid_from": ["2026-11-01"], "cogs_source": ["console"]})
    a = add_gross_profit(_lines(), "POAS_EXACT", c, None, base)
    b = add_gross_profit(_lines(), "POAS_EXACT", c, None, pd.concat([base, edit]))
    assert list(a.unit_cogs) == [6000.0, 6000.0]
    assert list(b.unit_cogs) == [6000.0, 8000.0]           # October keeps its cost; 20 Nov takes the 1 Nov edit
    late = edit.assign(valid_from=["2026-12-01"])
    assert list(add_gross_profit(_lines(), "POAS_EXACT", c, None, pd.concat([base, late])).unit_cogs) == [6000.0, 6000.0]


def test_dated_cost_assumptions_carry_forward_and_apply_by_date():
    rows = [{"key": "shipping_per_order", "value": "250", "valid_from": ""},
            {"key": "gateway_fee_pct_prepaid", "value": "2", "valid_from": ""},
            {"key": "shipping_per_order", "value": "400", "valid_from": "2026-11-10"}]
    periods = dated_cost_assumptions(rows)
    assert [d for d, _ in periods] == ["", "2026-11-10"]
    assert periods[1][1].shipping == 400 and periods[1][1].gateway_pct == 0.02   # gateway carried forward
    g = add_gross_profit(_lines(), "POAS_ESTIMATED", periods, type("M", (), {"margin": lambda self, a, b: 0.3})(), None)
    assert round(g.order_costs.iloc[0] - g.order_costs.iloc[1]) == -150          # Oct order: 250, Nov order: 400


def _brand(tmp_path):
    root = tmp_path / "brand-c"
    (root / "inputs").mkdir(parents=True)
    pd.DataFrame({"sku": ["S1"], "product_title": ["Ring"], "unit_cogs": [6000.0], "valid_from": ["2026-11-25"]}) \
        .to_csv(root / "inputs" / "sku_cogs.csv", index=False)
    pd.DataFrame({"key": ["shipping_per_order"], "value": ["250"], "unit": ["INR"], "basis": ["owner"]}) \
        .to_csv(root / "inputs" / "cost_assumptions.csv", index=False)
    return root


def test_console_cost_edits_are_dated_logged_and_restating_needs_a_reason(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    monkeypatch.setattr(api, "rebuild", lambda r: {"ok": True, "rebuild": "skipped in test"})
    api.edit_sku_cost(root, "s1", 6500, "owner")
    rows = pd.read_csv(root / "inputs" / "sku_cogs.csv")
    assert len(rows) == 2 and rows.unit_cogs.tolist()[-1] == 6500 and rows.cogs_source.tolist()[-1] == "console"
    with pytest.raises(ValueError, match="reason"):
        api.edit_sku_cost(root, "S1", 5000, "owner", valid_from="2025-01-01")
    api.edit_sku_cost(root, "S1", 5000, "owner", valid_from="2025-01-01", why="supplier invoice was wrong")
    api.edit_assumption(root, "shipping_per_order", 300, "owner")
    log = [json.loads(x) for x in (root / "inputs" / "cost_edits.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["what"] for x in log] == ["sku_cost", "sku_cost", "assumption"]
    assert log[1]["restate"] and log[1]["why"] and log[0]["old"] == 6000 and log[2]["old"] == 250
    c = api.costs(root)
    assert c["skus"][0]["unit_cost"] == 6500 and len(c["skus"][0]["history"]) == 3
    assert c["assumptions"][0]["value"] == 300
    with pytest.raises(ValueError):
        api.edit_sku_cost(root, "NOPE", 1, "owner")


def test_rejecting_a_proposal_needs_a_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "actions", lambda r: {"items": [{"ticket_id": "T-1"}]})
    with pytest.raises(ValueError, match="why"):
        api.decide(tmp_path, "T-1", "rejected", "owner", "")
    with pytest.raises(ValueError, match="unknown ticket"):
        api.decide(tmp_path, "T-9", "approved", "owner")
    with pytest.raises(ValueError):
        api.decide(tmp_path, "T-1", "maybe", "owner")
