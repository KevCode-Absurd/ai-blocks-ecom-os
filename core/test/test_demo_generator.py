"""core/demo: the example spec builds every raw file the real pipeline reads, and its money ties out."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
import yaml

from core.demo import generate

EXAMPLE = Path(generate.__file__).with_name("example_spec.yaml")


def _brand(tmp: Path) -> Path:
    root = tmp / "clients" / "sample-card-co"
    generate.write_example(root)     # what `python -m core.demo example` writes: spec, product list, ads
    return root


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = _brand(tmp_path_factory.mktemp("demo"))
    res = generate.build(root, today=date(2026, 12, 3), sync=False)
    return root, res


def test_writes_the_files_the_pipeline_reads(built):
    root, _ = built
    for rel in ("meta/insights_account_daily.csv", "meta/campaigns.csv", "meta/adsets.csv", "meta/ads.csv",
                "meta/activity_log.csv", "inputs/order_lines.csv", "inputs/shipments.csv", "inputs/gateway_ledger.csv",
                "inputs/channel_spend_google_ads.csv", "workspace.yaml", "brand_brain.json", "founder.yaml"):
        assert (root / rel).exists(), rel
    ws = yaml.safe_load((root / "workspace.yaml").read_text(encoding="utf-8"))
    assert ws.get("demo") is True                      # the console shows the "Demo brand" note


def test_meta_structure_has_the_columns_agents_read(built):
    root, _ = built
    cols = set(pd.read_csv(root / "meta" / "adsets.csv", nrows=0).columns)
    assert {"bid_amount", "budget_level", "n_custom_audiences", "daily_budget", "effective_status"} <= cols
    brain = json.loads((root / "brand_brain.json").read_text(encoding="utf-8"))
    assert isinstance(brain["guardrails"]["autonomy_level"], int)   # the decision ledger stores a number


def test_budget_changes_read_like_meta_and_nothing_is_dated_after_today(built):
    root, _ = built
    log = pd.read_csv(root / "meta" / "activity_log.csv", dtype=str)
    moves = log[log.event_type == "Campaign budget updated"]
    assert not moves.empty and moves.new_value.str.match(r"^[\d.]+ USD Per day$").all()
    assert (log.datetime_ist.str[:10] <= "2026-12-03").all()


def test_money_ties_out_to_the_spec(built):
    root, _ = built
    spec = yaml.safe_load((root / "demo_spec.yaml").read_text(encoding="utf-8"))
    y = generate.economics(root)["2026"]
    assert 0.8 * spec["revenue"]["annual"][2026] < y["revenue"] < 1.1 * spec["revenue"]["annual"][2026]
    assert 60 < y["gross_margin_pct"] < 80
    assert abs(y["meta_spend"] / y["revenue"] - spec["meta"]["spend_share"]) < 0.04
