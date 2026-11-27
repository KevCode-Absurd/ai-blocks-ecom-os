"""Milestone 0 gate: Brand Brain contract + 7 core DuckDB tables + ledger chain."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from core.memory import episodic_ledger, warehouse
from core.memory.brand_brain import BrandBrain, MarginMode, load_brand_brain, load_schema

EXAMPLE = Path(__file__).parent / "fixtures" / "brand_brain.example.json"


def _example() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def _both_accept(data: dict) -> bool:
    schema_ok = jsonschema.Draft202012Validator(load_schema()).is_valid(data)
    try:
        BrandBrain.model_validate(data)
        model_ok = True
    except ValidationError:
        model_ok = False
    assert schema_ok == model_ok, f"schema says {schema_ok}, Pydantic says {model_ok}"
    return model_ok


# --- Brand Brain contract ---------------------------------------------------

def test_schema_is_valid_draft_2020_12():
    jsonschema.Draft202012Validator.check_schema(load_schema())


def test_example_loads_through_schema_and_model():
    brain = load_brand_brain(EXAMPLE)
    assert brain.economics.margin_mode == MarginMode.POAS_ESTIMATED.value
    assert brain.card_filter()["market_nuance"] == "india_cod_heavy"


@pytest.mark.parametrize("mode,extra", [
    ("POAS_EXACT", {"cogs_source": {"kind": "google_sheet", "google_sheet_id": "sheet-id"}}),
    ("POAS_ESTIMATED", {"avg_gross_margin_pct": 62}),
    ("POAS_ESTIMATED", {"category_margins_pct": {"Bracelets": 30, "Earrings": 20}}),
    ("ROAS_MER_FALLBACK", {"target_roas": 2.5}),
    ("ROAS_MER_FALLBACK", {"target_mer": 3.0}),
])
def test_each_margin_tier_accepted_with_its_inputs(mode, extra):
    data = _example()
    data["economics"] = {"margin_mode": mode, **extra}
    assert _both_accept(data)


@pytest.mark.parametrize("mode", ["POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK"])
def test_each_margin_tier_rejected_without_its_inputs(mode):
    data = _example()
    data["economics"] = {"margin_mode": mode}
    assert not _both_accept(data)


@pytest.mark.parametrize("path,value", [
    (("identity", "market"), "europe"),
    (("identity", "currency"), "inr"),
    (("identity", "spend_tier"), "huge"),
    (("guardrails", "autonomy_level"), 3),
    (("guardrails", "max_scale_pct_48h"), 25),
    (("guardrails", "kill_floor_cpa_multiple"), 1.2),
    (("economics", "avg_gross_margin_pct"), 140),
    (("economics", "category_margins_pct"), {"Rings": 120}),
    (("identity", "store_platform"), "magento"),
    (("brand_id",), "Brand 01"),
    (("schema_version",), "0.2"),
])
def test_schema_and_model_reject_the_same_bad_values(path, value):
    data = _example()
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert not _both_accept(data)


def test_unknown_fields_rejected_by_both():
    data = _example()
    data["identity"]["nickname"] = "x"
    assert not _both_accept(data)


def test_missing_part_rejected_by_both():
    for part in ("identity", "economics", "catalog", "creative", "guardrails"):
        data = _example()
        del data[part]
        assert not _both_accept(data), part


def test_enums_match_between_schema_and_model():
    schema = load_schema()
    identity = schema["properties"]["identity"]["properties"]
    model_fields = BrandBrain.model_json_schema()["$defs"]
    for field, enum_name in [("market", "Market"), ("spend_tier", "SpendTier"), ("store_platform", "StorePlatform"),
                             ("conversion_volume", "ConversionVolume"), ("aov_tier", "AovTier")]:
        assert set(identity[field]["enum"]) == set(model_fields[enum_name]["enum"]), field
    modes = schema["properties"]["economics"]["properties"]["margin_mode"]["enum"]
    assert set(modes) == {m.value for m in MarginMode}


# --- Warehouse ------------------------------------------------------------

def test_core_tables_initialise(tmp_path):
    path = tmp_path / "brand-test" / "warehouse.duckdb"
    con = warehouse.connect(path)
    warehouse.init_schema(con)
    warehouse.init_schema(con)  # idempotent
    assert warehouse.missing_tables(con) == []
    # the playbook's nine core tables are all present, plus the derived and app tables around them
    assert set(warehouse.PLAYBOOK_TABLES) == {
        "meta_daily_insights", "meta_creatives", "meta_activity_log", "orders_enriched", "sku_cogs_master",
        "sales_calendar", "decision_ledger", "experiments", "eval_runs",
    }
    assert set(warehouse.PLAYBOOK_TABLES) <= set(warehouse.CORE_TABLES)
    assert con.execute("SELECT current_setting('memory_limit')").fetchone()[0].startswith("1.8")  # 2 GB cap
    con.close()


def test_cli_init_and_check(tmp_path):
    path = str(tmp_path / "w.duckdb")
    assert warehouse.main(["check", path]) == 1
    assert warehouse.main(["init", path]) == 0
    assert warehouse.main(["check", path]) == 0


def test_margin_mode_check_constraint():
    con = warehouse.connect()
    warehouse.init_schema(con)
    with pytest.raises(Exception):
        con.execute(
            "INSERT INTO orders_enriched (order_id, line_id, order_ts, order_date, quantity, price, margin_mode) "
            "VALUES ('1','1',now(),current_date,1,100,'GUESS')"
        )


# --- Ledger -----------------------------------------------------------------

def test_ledger_chain_detects_tampering():
    con = warehouse.connect()
    warehouse.init_schema(con)
    episodic_ledger.append_event(con, ticket_id="T-1", event_type="proposed", actor="decision-planner",
                                 skill="decision-planner", autonomy_level=2,
                                 payload={"action": "scale", "pct": 15, "note": "₹ test"})
    episodic_ledger.append_event(con, ticket_id="T-1", event_type="approved", actor="owner",
                                 payload={"by": "owner"})
    episodic_ledger.append_event(con, ticket_id="T-1", event_type="executed", actor="deployer",
                                 payload={"dry_run": True})
    assert episodic_ledger.verify_chain(con) == []

    con.execute("UPDATE decision_ledger SET payload = '{\"action\":\"scale\",\"pct\":90}' WHERE seq = 1")
    assert episodic_ledger.verify_chain(con) == [1]


def test_ledger_rejects_unknown_event_type():
    con = warehouse.connect()
    warehouse.init_schema(con)
    with pytest.raises(Exception):
        episodic_ledger.append_event(con, ticket_id="T-2", event_type="auto_spend", actor="x", payload={})
    assert con.execute("SELECT count(*) FROM decision_ledger").fetchone()[0] == 0
