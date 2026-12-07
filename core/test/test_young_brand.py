"""A young brand (a few months old, small spend, no customer ids, no repeat buyers, no Meta age/gender or placement
breakdowns) runs the history scripts without a crash: each step that cannot work yet says why and exits cleanly.
Synthetic data only; no network, no client data."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pandas as pd

from core.memory import warehouse

SK = Path(__file__).resolve().parents[2] / "agents" / "d2c-meta-media-buyer" / "skills"


def _mod(skill: str, name: str):
    spec = importlib.util.spec_from_file_location(f"_y_{name}", SK / skill / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _brand(root: Path, *, customers: bool = False) -> Path:
    """Three months of single-line orders; with customers=True every order is a different buyer (no repeats)."""
    (root / "inputs").mkdir(parents=True)
    (root / "meta").mkdir()
    rows = []
    for i, day in enumerate(pd.date_range("2026-09-01", "2026-11-28", freq="D")):
        rows.append({"order_id": 1000 + i, "line_id": 1, "customer_id": f"c{i}" if customers else None, "order_ts": f"{day:%Y-%m-%d}",
                     "sku": f"S{i % 3}", "product_name": "kit", "product_group": "Kit", "product_type": f"T{i % 3}",
                     "quantity": 1, "price": 1500, "discount": 0, "payment_mode": "prepaid", "status": "completed",
                     "returned": False, "refund": 0, "utm_source": ""})
    pd.DataFrame(rows).to_csv(root / "inputs" / "order_lines.csv", index=False)
    (root / "inputs" / "category_margins.csv").write_text("product_group,product_type,gross_margin_pct,basis\n*,*,50,test\n",
                                                          encoding="utf-8")
    ads = []
    for m in ("2026-09", "2026-10", "2026-11"):
        for a in range(4):                                   # small ads: none near the creative library spend floor
            ads.append({"month": m, "ad_id": f"9{a}", "ad_name": f"ad {a}", "campaign_name": "Prospecting", "adset_name": "Broad",
                        "spend": 2000, "impressions": 40000, "link_clicks": 400, "purchases": 2, "purchase_value": 3000,
                        "video_avg_watch_time_s": 0, "video_plays": 0})
    pd.DataFrame(ads).to_csv(root / "meta" / "insights_ad_monthly.csv", index=False)
    pd.DataFrame([{"ad_id": f"9{a}", "format": "image", "primary_text": "Shop now", "headline": "Kit", "video_ids": "",
                   "video_lengths_s": "", "image_hash": f"h{a}"} for a in range(4)]).to_csv(
        root / "meta" / "creatives.csv", index=False)
    con = warehouse.connect(root / "warehouse.duckdb")       # labels and funnel stage, but no breakdown pulls
    con.execute("CREATE TABLE main.ad_elements (ad_id VARCHAR, format VARCHAR, cta_button VARCHAR)")
    con.execute("CREATE TABLE main.adset_audiences (adset_id VARCHAR, funnel_stage VARCHAR)")
    con.close()
    return root


def test_has_table(tmp_path):
    con = warehouse.connect(tmp_path / "w.duckdb")
    con.execute("CREATE SCHEMA raw")
    con.execute("CREATE TABLE raw.meta_ad_monthly (x INT)")
    assert warehouse.has_table(con, "raw.meta_ad_monthly")
    assert not warehouse.has_table(con, "raw.meta_ad_monthly_by_age_gender")
    con.close()


def test_creative_cells_without_breakdowns_is_blocked(tmp_path):
    root = _brand(tmp_path / "b")
    r = _mod("creative-intel", "creative_cells").run(str(root))
    assert r["status"] == "BLOCKED" and r["data_request"] == "meta_breakdowns"
    out = root / "outputs" / "creative-intel"
    assert json.loads((out / "element_winners.json").read_text(encoding="utf-8"))["status"] == "BLOCKED"
    assert pd.read_csv(out / "element_cells.csv").empty                     # a header, no stale cells


def test_regression_and_deep_skip_when_no_ad_passes_the_floor(tmp_path):
    root = _brand(tmp_path / "b")
    r = _mod("creative-intel", "creative_regression").run(str(root), None)
    assert r["status"] == "SKIPPED" and r["ads"] == 0
    scored = pd.read_csv(root / "outputs" / "creative-intel" / "ads_scored.csv")
    assert scored.empty and {"spend", "copy_words", "est_gp"} <= set(scored.columns)
    assert _mod("creative-intel", "creative_deep").run(str(root))["status"] == "SKIPPED"
    assert _mod("creative-intel", "creative_similarity").run(str(root))["ads_indexed"] == 0


def test_ltv_without_customer_ids_is_blocked(tmp_path):
    root = _brand(tmp_path / "b")
    r = _mod("data-analyst", "ltv_sequence_engine").run(str(root))
    assert r["status"] == "BLOCKED" and "customer id" in r["reason"]
    assert json.loads((root / "outputs" / "data-analyst" / "ltv_summary.json").read_text(encoding="utf-8"))["status"] == "BLOCKED"


def test_ltv_with_no_repeat_buyers_gives_empty_transitions(tmp_path):
    root = _brand(tmp_path / "b", customers=True)
    r = _mod("data-analyst", "ltv_sequence_engine").run(str(root))
    assert r["status"] == "OK" and r["repeat_customer_share"] == 0 and r["top_next_products"] == []
    assert pd.read_csv(root / "outputs" / "data-analyst" / "ltv_transitions_by_type.csv").empty


def test_blindspots_without_customer_ids(tmp_path):
    root = _brand(tmp_path / "b")
    res = _mod("account-auditor", "blindspots").run(root)
    by = {c["check"]: c for c in res["checks"]}
    assert by["existing_customers"]["status"] == "unknown"


def test_missing_slices_and_empty_csvs_are_read_as_nothing(tmp_path):
    root = _brand(tmp_path / "b")
    da = root / "outputs" / "data-analyst"
    da.mkdir(parents=True)
    (da / "slices_summary.json").write_text(json.dumps({"status": "OK", "slices": {"age_gender": "missing", "placement": "missing",
                                                                                     "device": "missing"}}), encoding="utf-8")
    text = "\n".join(_mod("record-keeper", "learnings_seed").lines(root))
    assert "Age and gender, last 12 months" not in text
    assert _mod("data-analyst", "owner_brief").phase3_sections(_ws(root), str, False) == []
    (root / "outputs" / "decision-planner").mkdir()
    (root / "outputs" / "decision-planner" / "slow_kills.csv").write_text("\n", encoding="utf-8")   # pandas: no columns
    assert _mod("record-keeper", "export_dashboard").rd(_ws(root), "decision-planner/slow_kills.csv") is None


def _ws(root: Path):
    from core.engine.workspace import Workspace
    return Workspace(root)
