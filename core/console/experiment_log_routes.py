"""Console desk routes for Recursive Experimentation Hub (Phase 8 / T8.6).

Routes:
  GET  /api/desk/experiment-log
  POST /api/desk/experiment-log/create
  POST /api/desk/experiment-log/verdict
  POST /api/desk/experiment-log/iterate
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import experiment_log


@route_get("desk/experiment-log")
def get_experiment_log_hub(root: Path, q: dict, ctx: dict) -> dict:
    return experiment_log.get_experiment_hub(root)


get_experiment_log_hub.nocache = True


@route_post("desk/experiment-log/create", role="editor", write=True)
def post_experiment_log_create(root: Path, body: dict, ctx: dict) -> dict:
    by = str((ctx or {}).get("by") or "owner")
    return experiment_log.create_experiment(root, body or {}, by=by)


@route_post("desk/experiment-log/verdict", role="editor", write=True)
def post_experiment_log_verdict(root: Path, body: dict, ctx: dict) -> dict:
    payload = dict(body or {})
    exp_id = str(payload.get("exp_id") or payload.get("id") or "").strip()
    if not exp_id:
        raise ValueError("Missing field: exp_id")
    by = str((ctx or {}).get("by") or "owner")
    return experiment_log.record_verdict(root, exp_id, payload, by=by)


@route_post("desk/experiment-log/iterate", role="editor", write=True)
def post_experiment_log_iterate(root: Path, body: dict, ctx: dict) -> dict:
    payload = dict(body or {})
    parent_id = str(
        payload.get("parent_id") or payload.get("parent_experiment_id") or payload.get("id") or ""
    ).strip()
    if not parent_id:
        raise ValueError("Missing field: parent_id")
    axis = str(payload.get("mutation_axis") or "").strip()
    by = str((ctx or {}).get("by") or "owner")
    return experiment_log.iterate_from_winner(root, parent_id, mutation_axis=axis, by=by)
