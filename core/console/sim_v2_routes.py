"""Console API routes for Predictive Creative Vector Simulator (PRDs 13–16).

Registered automatically via `core.console.desk_routes` under `/api/desk/sim2/*`:
  GET  /api/desk/sim2/space?cutoff=&space=joint&level=ad&backtest=0&refresh=0&metrics=0
  GET  /api/desk/sim2/neighbors?entity_id=&level=ad&space=joint&cutoff=&limit=10
  GET  /api/desk/sim2/live?cutoff=&horizon=30&backtest=0
  POST /api/desk/sim2/live/forecast        {entity_id, level, daily_budget?, budget_mult?, horizon_days?, cutoff?, backtest?}
  GET  /api/desk/sim2/sample_files
  POST /api/desk/sim2/upload/simulate      {files: [...], daily_budget?, horizon_days?, campaign_name?, objective?, cutoff?}
  GET  /api/desk/sim2/proposed?cutoff=&horizon=30
  POST /api/desk/sim2/proposed/simulate    {proposal_id, daily_budget?, horizon_days?, audience_type?, age_range?, gender?, placements?, cutoff?}

Note: never uses `?k=` query parameters (reserved by `serve.py` for share-link tokens).
Read-only against `warehouse.duckdb`; never writes to Meta.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.console.desk_routes import get, post
from core.sim import live_forecast, proposed_sim, upload_sim, vector_store


def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def _int(v: Any, default: int, lo: int = 1, hi: int = 365) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _float_or_none(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _cutoff(v: Any) -> str | None:
    s = str(v or "").strip()
    return s[:10] if len(s) >= 10 else None


@get("desk/sim2/space")
def sim2_space(root: Path, q: dict, ctx: dict):
    space = str(q.get("space") or "joint")
    level = str(q.get("level") or "ad")
    backtest = _bool(q.get("backtest"))
    refresh = _bool(q.get("refresh"))
    metrics = _bool(q.get("metrics"))
    cutoff = _cutoff(q.get("cutoff"))
    return vector_store.get_space_payload(
        root,
        cutoff_date=cutoff,
        space=space,
        level=level,
        backtest=backtest,
        refresh=refresh,
        include_backtest_metrics=metrics,
    )


@get("desk/sim2/neighbors")
def sim2_neighbors(root: Path, q: dict, ctx: dict):
    eid = str(q.get("entity_id") or "").strip()
    if not eid:
        raise ValueError("entity_id is required")
    level = str(q.get("level") or "ad")
    space = str(q.get("space") or "joint")
    limit = _int(q.get("limit"), 10, lo=1, hi=30)
    cutoff = _cutoff(q.get("cutoff"))
    backtest = _bool(q.get("backtest"))
    store = vector_store.build_vector_store(root, cutoff_date=cutoff, backtest=backtest)
    return vector_store.query_neighbors(
        store,
        entity_id=eid,
        level=level,
        space=space,
        limit=limit,
    )


def _resolve_horizon(raw_horizon: Any, start_date: Any = None, end_date: Any = None, default: int = 30) -> int:
    if end_date:
        try:
            from datetime import date as _d
            e = _d.fromisoformat(str(end_date).strip()[:10])
            s = _d.fromisoformat(str(start_date).strip()[:10]) if start_date else None
            if s is not None:
                diff = (e - s).days
                if diff >= 1:
                    return max(7, min(365, diff))
        except ValueError:
            pass
    return _int(raw_horizon, default, lo=7, hi=365)


@get("desk/sim2/live")
def sim2_live(root: Path, q: dict, ctx: dict):
    cutoff = _cutoff(q.get("cutoff"))
    horizon = _resolve_horizon(q.get("horizon"), cutoff, q.get("end_date"), default=30)
    backtest = _bool(q.get("backtest"))
    return live_forecast.get_live_overview(
        root,
        cutoff_date=cutoff,
        horizon_days=horizon,
        backtest=backtest,
    )


sim2_live.cacheable = True


@post("desk/sim2/live/forecast", role="viewer")
def sim2_live_forecast(root: Path, body: dict, ctx: dict):
    eid = str(body.get("entity_id") or "").strip()
    if not eid:
        raise ValueError("entity_id is required")
    level = str(body.get("level") or "campaign")
    if level not in ("ad", "adset", "campaign"):
        raise ValueError("level must be ad, adset, or campaign")
    cutoff = _cutoff(body.get("cutoff"))
    horizon = _resolve_horizon(body.get("horizon_days"), cutoff, body.get("end_date"), default=30)
    daily_budget = _float_or_none(body.get("daily_budget"))
    budget_mult = _float_or_none(body.get("budget_mult"))
    backtest = _bool(body.get("backtest"))
    return live_forecast.forecast_entity(
        root,
        entity_id=eid,
        level=level,
        daily_budget=daily_budget,
        budget_mult=budget_mult,
        horizon_days=horizon,
        cutoff_date=cutoff,
        backtest=backtest,
    )


@get("desk/sim2/sample_files")
def sim2_sample_files(root: Path, q: dict, ctx: dict):
    limit = _int(q.get("limit"), 16, lo=1, hi=30)
    return {"files": upload_sim.list_sample_creatives(root, max_files=limit)}


@post("desk/sim2/upload/simulate", role="viewer")
def sim2_upload_simulate(root: Path, body: dict, ctx: dict):
    files = body.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("Provide at least one creative in files")
    if len(files) > 20:
        raise ValueError("At most 20 creatives per simulation")
    daily_budget = _float_or_none(body.get("daily_budget"))
    cutoff = _cutoff(body.get("cutoff"))
    horizon = _resolve_horizon(body.get("horizon_days"), cutoff, body.get("end_date"), default=30)
    campaign_name = str(body.get("campaign_name") or "").strip() or None
    objective = str(body.get("objective") or "roas")
    allow_api = os.environ.get("ECOMOS_AI_OFF") != "1"
    if body.get("allow_api") is False:
        allow_api = False
    return upload_sim.simulate_upload(
        root,
        files=files,
        daily_budget=daily_budget,
        horizon_days=horizon,
        campaign_name=campaign_name,
        objective=objective,
        cutoff_date=cutoff,
        allow_api=allow_api,
    )


@get("desk/sim2/proposed")
def sim2_proposed(root: Path, q: dict, ctx: dict):
    cutoff = _cutoff(q.get("cutoff"))
    horizon = _resolve_horizon(q.get("horizon"), cutoff, q.get("end_date"), default=30)
    allow_api = os.environ.get("ECOMOS_AI_OFF") != "1"
    return proposed_sim.get_proposed_campaigns(
        root,
        cutoff_date=cutoff,
        horizon_days=horizon,
        allow_api=allow_api,
    )


@post("desk/sim2/proposed/simulate", role="viewer")
def sim2_proposed_simulate(root: Path, body: dict, ctx: dict):
    pid = str(body.get("proposal_id") or "").strip() or "custom"
    daily_budget = _float_or_none(body.get("daily_budget"))
    cutoff = _cutoff(body.get("cutoff"))
    horizon = _resolve_horizon(body.get("horizon_days"), cutoff, body.get("end_date"), default=30)
    allow_api = os.environ.get("ECOMOS_AI_OFF") != "1"
    return proposed_sim.simulate_proposed_campaign(
        root,
        proposal_id=pid,
        daily_budget=daily_budget,
        horizon_days=horizon,
        audience_type=body.get("audience_type"),
        age_range=body.get("age_range"),
        gender=body.get("gender"),
        placements=body.get("placements"),
        cutoff_date=cutoff,
        allow_api=allow_api,
    )
