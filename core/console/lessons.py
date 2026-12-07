"""Account lessons for the console: what this account has taught the agent, as chart data.

GET /api/lessons returns
  kill_scale  every prospecting ad (spend, CPA, zone), the cut and scale lines, zone shares  (decision-planner/kill_scale.py)
  budget      past budget changes as dots, the step bands and the learned step              (decision-planner/budget_response.py)
  audiences   coverage (tested / never tried), ROAS by spend level per audience type, firm cells (data-analyst/audience_scale.py)
  elements    element x age-gender heatmap cells, firm readings, the CTA button reading      (creative-intel/creative_cells.py)
Each part is read from its output file; a missing part is computed from the warehouse (seconds, no Meta calls).
POST /api/lessons/refresh recomputes all four.
"""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

from core.engine.workspace import AGENT_DIR

PARTS = {
    "kill_scale": ("decision-planner", "kill_scale.py", "outputs/decision-planner/kill_scale.json"),
    "budget": ("decision-planner", "budget_response.py", "outputs/decision-planner/budget_summary.json"),
    "audiences": ("data-analyst", "audience_scale.py", "outputs/data-analyst/audience_scale.json"),
    "elements": ("creative-intel", "creative_cells.py", "outputs/creative-intel/element_winners.json"),
}
HEAT_ELEMENTS = ["shot type", "shoot style", "shot (from v1 labels)", "format", "talent", "talent gender", "hook", "offer",
                 "length", "text on creative", "setting", "styling", "CTA button"]


def _script(skill: str, name: str):
    p = AGENT_DIR / "skills" / skill / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"_lessons_{name[:-3]}", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _json(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _csv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with p.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _f(v):
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def refresh(root: Path, only: list[str] | None = None) -> dict:
    out = {}
    for k, (skill, name, _) in PARTS.items():
        if only and k not in only:
            continue
        try:
            _script(skill, name).run(str(root))
            out[k] = "ok"
        except Exception as e:
            out[k] = f"{type(e).__name__}: {e}"[:300]
    return out


def lessons(root: Path) -> dict:
    root = Path(root)
    missing = [k for k, (_, _, f) in PARTS.items() if not (root / f).exists()]
    errors = refresh(root, missing) if missing else {}
    ks = _json(root / PARTS["kill_scale"][2]) or {}
    bs = _json(root / PARTS["budget"][2]) or {}
    au = _json(root / PARTS["audiences"][2]) or {}
    el = _json(root / PARTS["elements"][2]) or {}

    steps = [{"date": r["date"], "name": r.get("entity_name"), "step": _f(r["step_pct"]), "net": _f(r.get("net_roas_change_3d")),
              "band": r["band"], "n": int(float(r.get("n_changes") or 1)), "clean": r.get("clean") == "True"}
             for r in _csv(root / "outputs/decision-planner/budget_steps.csv")]
    cov = [{"group": r["group"], "family": r["family"], "spend": _f(r["spend"]), "roas": _f(r["roas"]), "adsets": _f(r["adsets"]),
            "verdict": r["verdict"], "idea": r.get("test_idea") or None, "last": r.get("last_month") or None}
           for r in _csv(root / "outputs/data-analyst/audience_coverage.csv")]
    curve = [{"type": r["audience_type"], "level": r["level"], "index": _f(r["index"]), "lo": _f(r["ci90_lo"]), "hi": _f(r["ci90_hi"]),
              "adsets": _f(r["units"]), "spend": _f(r["spend"])} for r in _csv(root / "outputs/data-analyst/audience_scale_curve.csv")]
    acells = [{"view": r["view"], "type": r["audience_type"], "segment": r.get("segment") or None, "placement": r.get("placement") or None,
               "format": r.get("format") or None, "index": _f(r["index"]), "lo": _f(r["ci90_lo"]), "hi": _f(r["ci90_hi"]),
               "spend": _f(r["spend"]), "firm": r["firm"] == "True"} for r in _csv(root / "outputs/data-analyst/audience_cells.csv")]
    heat = [{"element": r["element"], "value": r["value_label"], "segment": r["segment"], "index": _f(r["index"]),
             "lo": _f(r["ci90_lo"]), "hi": _f(r["ci90_hi"]), "spend": _f(r["spend"]), "units": _f(r["units"]), "firm": r["firm"] == "True"}
            for r in _csv(root / "outputs/creative-intel/element_cells.csv")
            if r["view"] == "by age-gender" and r["element"] in HEAT_ELEMENTS]
    return {
        "kill_scale": {k: ks.get(k) for k in ("window", "days", "target_cpa", "target_source", "target_roas", "certainty", "ads",
                                              "zones", "lines", "no_purchase_kill_spend", "top_2pct_share_of_spend", "healthy")} if ks else None,
        "budget": {"learned": bs.get("learned"), "bands": bs.get("bands"), "baseline": bs.get("baseline"),
                   "breakeven_roas": bs.get("breakeven_roas"), "period": bs.get("period"), "changes": bs.get("changes"),
                   "clean_changes": bs.get("clean_changes"), "steps": steps} if bs else None,
        "audiences": {"coverage": cov, "curve": curve, "elasticity": au.get("scale_elasticity"), "cells": acells,
                      "firm": au.get("firm_cells"), "caveats": au.get("caveats")} if au else None,
        "elements": {"heat": heat, "better": el.get("better"), "worse": el.get("worse"), "cta": el.get("cta_buttons"),
                     "v2": el.get("v2_visual_labels"), "ads_with_labels": el.get("ads_with_labels"), "caveats": el.get("caveats")} if el else None,
        "errors": {k: v for k, v in errors.items() if v != "ok"},
    }
