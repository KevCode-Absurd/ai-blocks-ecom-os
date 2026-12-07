"""Collect every skill's output into outputs/report.json: the one file the dashboard reads.

Also carries the raw inputs the dashboard needs to recompute gross profit live when the owner
edits margins or per-order costs (category sales by month, store totals, Meta spend/value).

    python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/build_report.py clients/brand-01
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace
from core.memory import warehouse
from core.memory.episodic_ledger import verify_chain


def j(ws, rel):
    p = ws.outputs / rel
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def t(ws, rel, cols=None, n=None, base=None):
    p = (base or ws.outputs) / rel
    if not p.exists():
        return None
    d = pd.read_csv(p)
    if cols:
        d = d[[c for c in cols if c in d.columns]]
    if n:
        d = d.head(n)
    return json.loads(d.to_json(orient="records", double_precision=4))


def run(path: str) -> dict:
    ws = Workspace(path)
    led = None
    db = ws.root / "warehouse.duckdb"
    if db.exists():
        con = warehouse.connect(db)
        led = {"events": con.execute("SELECT count(*) FROM decision_ledger").fetchone()[0], "broken_rows": verify_chain(con)}
        con.close()
    camp_cols = ["campaign_id", "campaign_name", "objective", "focus", "margin_basis", "first_month", "last_month", "months_active"] + [
        f"{w}_{k}" for w in ("lifetime", "last_12m", "last_3m") for k in ("spend", "purchases", "value", "roas", "est_gp", "poas", "gp_after_ads", "roas_trap")]
    rep = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "brand": ws.brain(),
        "brand_assumptions": json.loads((ws.root / "brand_brain.assumptions.json").read_text(encoding="utf-8")) if (ws.root / "brand_brain.assumptions.json").exists() else None,
        "provenance": ws.provenance().stamp(),
        "manifest": j(ws, "run_manifest.json"),
        "readiness": j(ws, "readiness.json"),
        "data_requests_md": (ws.outputs / "data_requests.md").read_text(encoding="utf-8") if (ws.outputs / "data_requests.md").exists() else None,
        "signal": j(ws, "signal-qa/signal.json"),
        "retro": {"summary": j(ws, "data-analyst/retro_summary.json"), "monthly": t(ws, "data-analyst/retro_monthly.csv"),
                  "campaigns": t(ws, "data-analyst/retro_campaigns.csv", camp_cols, 80)},
        "slices": {"summary": j(ws, "data-analyst/slices_summary.json"),
                   "age_gender_12m": t(ws, "data-analyst/slices_age_gender_last_12m.csv"),
                   "age_gender_lifetime": t(ws, "data-analyst/slices_age_gender_lifetime.csv"),
                   "placement_12m": t(ws, "data-analyst/slices_placement_last_12m.csv", n=25),
                   "device_12m": t(ws, "data-analyst/slices_device_last_12m.csv"),
                   "region_12m": t(ws, "data-analyst/slices_region_last_12m.csv", n=20),
                   "age_gender_format": t(ws, "data-analyst/slices_age_gender_format.csv")},
        "ltv": {"summary": j(ws, "data-analyst/ltv_summary.json"), "gateway_by_type": t(ws, "data-analyst/ltv_gateway_by_type.csv"),
                "gateway_by_sku": t(ws, "data-analyst/ltv_gateway_by_sku.csv", n=25),
                "transitions": t(ws, "data-analyst/ltv_transitions_by_type.csv", n=60), "paths": t(ws, "data-analyst/ltv_paths_xyz.csv")},
        "timeline": {"summary": j(ws, "data-analyst/timeline_summary.json"), "monthly": t(ws, "data-analyst/timeline.csv")},
        "audit": j(ws, "account-auditor/audit.json"),
        "creative": {"stats": j(ws, "creative-intel/creative_stats.json"),
                     "ads": t(ws, "creative-intel/creative_ads.csv", ["ad_id", "ad_name", "format", "product", "first_month", "last_month", "spend", "purchases",
                                                                       "purchase_value", "roas", "poas", "gp_after_ads", "ctr", "hook_rate", "hold_rate", "cpm",
                                                                       "ctr_half_life_months"], 120)},
        "lessons": j(ws, "decision-planner/lessons.json"),
        "tickets": j(ws, "decision-planner/tickets.json"),
        "test_plan": j(ws, "experiment-manager/test_plan.json"),
        "narratives": j(ws, "narratives.json"),
        "inputs_for_what_if": {
            "store_monthly": t(ws, "inputs/store_monthly.csv", base=ws.root),
            "sales_by_category_monthly": t(ws, "inputs/sales_by_category_monthly.csv", base=ws.root),
            "category_margins": t(ws, "inputs/category_margins.csv", base=ws.root),
            "cost_assumptions": t(ws, "inputs/cost_assumptions.csv", base=ws.root),
            "tracker": t(ws, "inputs/business_tracker/monthly_tracker.csv", base=ws.root),
            "targets_2026": t(ws, "inputs/business_tracker/targets_2026.csv", base=ws.root),
            "sales_calendar": t(ws, "inputs/business_tracker/sales_calendar.csv", base=ws.root),
        },
        "ledger": led,
    }
    (ws.outputs / "report.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
    size = (ws.outputs / "report.json").stat().st_size
    return {"status": "OK", "report": "outputs/report.json", "bytes": size, "ledger": led,
            "sections": [k for k, v in rep.items() if v is not None]}


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
