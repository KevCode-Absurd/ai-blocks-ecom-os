"""Phase 2 exit gate: the profit and signal pipeline runs end to end on a small made-up brand under all three margin
tiers, labels every output with its tier, falls back per line when a SKU has no cost, and never prints a profit
number when there are no costs at all."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.engine.workspace import Workspace

ROOT = Path(__file__).resolve().parents[2]
SK = ROOT / "agents/d2c-meta-media-buyer/skills"


def _script(rel: str):
    spec = importlib.util.spec_from_file_location(rel.replace("/", "_"), SK / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


retro = _script("data-analyst/scripts/retro_attribution.py")
poas = _script("data-analyst/scripts/retro_poas.py")
brief = _script("data-analyst/scripts/owner_brief.py")
signal = _script("signal-qa/scripts/signal_check.py")


def make_brand(root: Path, tier: str) -> Path:
    """Two months of a tiny store: rings and chains, one sale week with a gift, Meta spend every day."""
    for d in ("inputs", "meta", "outputs"):
        (root / d).mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)
    days = pd.date_range("2026-01-01", "2026-02-28")
    rows, oid = [], 1000
    for i, day in enumerate(days):
        for _ in range(3 + (day.day in range(10, 16))):          # more orders in the sale week
            oid += 1
            ring = rng.random() < 0.5
            rows.append({"order_id": oid, "line_id": 1, "customer_id": f"c{rng.integers(0, 60)}", "order_ts": day,
                         "sku": ("RING-" if ring else "CHAIN-") + str(rng.integers(1, 4)), "product_name": "x",
                         "product_group": "Gold", "product_type": "Rings" if ring else "Chain", "quantity": 1,
                         "price": 40000.0 if ring else 20000.0, "discount": 2000.0, "payment_mode": "prepaid",
                         "status": "completed", "returned": False, "refund": 0})
    pd.DataFrame(rows).to_csv(root / "inputs/order_lines.csv", index=False)
    pd.DataFrame({"key": ["tax_pct_included_in_price", "shipping_per_order", "gateway_fee_pct_prepaid"],
                  "value": [3, 300, 2], "unit": ["%", "INR", "%"], "basis": ["owner", "Guess: courier", "owner"]}
                 ).to_csv(root / "inputs/cost_assumptions.csv", index=False)
    pd.DataFrame({"event_name": ["Winter sale"], "start_date": ["2026-01-10"], "end_date": ["2026-01-15"],
                  "event_type": ["sale"], "discount_pct": [10], "is_sale": [True], "status": ["confirmed"],
                  "gift_min_order": [35000], "gift_cost": [1000]}).to_csv(root / "inputs/sales_calendar.csv", index=False)
    meta = pd.DataFrame({"date_start": days.strftime("%Y-%m-%d"), "spend": 20000.0, "purchases": 2.0,
                         "purchase_value": 60000.0, "campaign_id": "1", "campaign_name": "TOF - Rings video"})
    meta.drop(columns=["campaign_id", "campaign_name"]).to_csv(root / "meta/insights_account_daily.csv", index=False)
    meta.to_csv(root / "meta/insights_campaign_daily.csv", index=False)
    (root / "brand_brain.json").write_text(json.dumps({"identity": {"name": "Test", "currency": "INR"},
                                                       "economics": {"target_roas": 3.0}}), encoding="utf-8")
    if tier in ("POAS_EXACT", "POAS_ESTIMATED"):
        pd.DataFrame({"product_group": ["Gold", "Gold", "*"], "product_type": ["Rings", "Chain", "*"],
                      "gross_margin_pct": [30, 20, 25]}).to_csv(root / "inputs/category_margins.csv", index=False)
    if tier == "POAS_EXACT":   # RING-3 has no cost on purpose: it must fall back to the Rings margin, not vanish
        pd.DataFrame({"sku": ["RING-1", "RING-2", "CHAIN-1", "CHAIN-2", "CHAIN-3"],
                      "unit_cogs": [26000, 26000, 15000, 15000, 15000]}).to_csv(root / "inputs/sku_cogs.csv", index=False)
    return root


def run_all(root: Path) -> dict:
    return {"signal": signal.run(str(root)), "retro": retro.run(str(root)), "poas": poas.run(str(root)),
            "brief": brief.build(str(root))}


@pytest.mark.parametrize("tier", ["POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK"])
def test_every_tier_runs_end_to_end_and_says_its_tier(tmp_path, tier):
    root = make_brand(tmp_path, tier)
    assert Workspace(root).margin_mode() == tier
    r = run_all(root)
    assert r["retro"]["status"] == "OK" and r["retro"]["margin_mode"] == tier
    assert r["poas"]["status"] == "OK" and r["poas"]["margin_mode"] == tier
    assert r["brief"]["margin_mode"] == tier
    for f in ("poas_by_day_type.csv", "poas_meta_vs_store.csv"):
        assert set(pd.read_csv(root / "outputs/data-analyst" / f).margin_mode) == {tier}
    text = (root / "outputs/data-analyst/owner_brief.md").read_text(encoding="utf-8")
    if tier == "ROAS_MER_FALLBACK":
        assert "break even" not in text and "Gross profit for every" not in text
        assert "unknown until product costs arrive" in text and "Send product costs" in text
    else:
        assert "break-even ROAS" in text and "Gross profit for every" in text


def test_exact_tier_falls_back_per_line_and_charges_gifts(tmp_path):
    root = make_brand(tmp_path, "POAS_EXACT")
    g, prov = Workspace(root).lines_with_gp()
    assert g.gross_profit.notna().all()                              # uncosted RING-3 lines still have a profit
    assert any("used category margins" in n for n in prov.notes)
    gifted = g[g.gift_cost > 0]
    assert len(gifted) and gifted.order_ts.between("2026-01-10", "2026-01-15").all() and (gifted.price >= 35000).all()


def test_store_profit_matches_between_months_days_and_lines(tmp_path):
    root = make_brand(tmp_path, "POAS_EXACT")
    run_all(root)
    g, _ = Workspace(root).lines_with_gp()
    days = pd.read_csv(root / "outputs/data-analyst/poas_by_day_type.csv")
    months = pd.read_csv(root / "outputs/data-analyst/retro_monthly.csv")
    assert abs(days.gp.sum() - g.gross_profit.sum()) < 1
    assert abs(months.gp.sum() - g.gross_profit.sum()) < 1


def test_roas_trap_is_flagged_when_roas_beats_target_but_profit_does_not(tmp_path):
    root = make_brand(tmp_path, "POAS_EXACT")
    run_all(root)
    c = pd.read_csv(root / "outputs/data-analyst/retro_campaigns.csv").iloc[0]
    assert c.focus == "Rings" and c.lifetime_roas == 3.0            # Meta ROAS 3.0 meets the 3.0 target...
    assert c.lifetime_poas < 1 and bool(c.lifetime_roas_trap)        # ...but a rings margin cannot pay for it
