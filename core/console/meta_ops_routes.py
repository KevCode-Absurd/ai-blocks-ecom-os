"""Console desk routes for the 5-Job Meta Ads Operations Hub (#meta-ops).

Routes:
  GET  /api/desk/meta-ops/rules
  POST /api/desk/meta-ops/rules
  GET  /api/desk/meta-ops/sweep
  POST /api/desk/meta-ops/sweep
  GET  /api/desk/meta-ops/creative-read
  POST /api/desk/meta-ops/creative-read/stress-test
  GET  /api/desk/meta-ops/concepts
  POST /api/desk/meta-ops/concepts/save
  GET  /api/desk/meta-ops/diagnose
  POST /api/desk/meta-ops/diagnose
  GET  /api/desk/meta-ops/draft/rules
  POST /api/desk/meta-ops/draft/learn
  POST /api/desk/meta-ops/draft/plan
  POST /api/desk/meta-ops/draft/build
  POST /api/desk/meta-ops/adapt
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.console import access
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import meta_ops


def _maybe_scrub(data: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    return access.scrub(data) if (ctx or {}).get("nomoney") else data


def _opt_float(val: Any) -> float | None:
    if val in (None, ""):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        raise ValueError("Expected numeric value") from None


@route_get("desk/meta-ops/rules")
def get_rules(root: Path, q: dict, ctx: dict) -> dict[str, Any]:
    return _maybe_scrub(meta_ops.get_house_rules(root), ctx)


get_rules.short = True


@route_post("desk/meta-ops/rules", role="editor", write=True)
def post_rules(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    return _maybe_scrub(meta_ops.save_house_rules(root, body or {}), ctx)


@route_get("desk/meta-ops/sweep")
def get_sweep(root: Path, q: dict, ctx: dict) -> dict[str, Any]:
    q = q or {}
    live = str(q.get("live") or "").strip().lower() in ("1", "true", "yes")
    return _maybe_scrub(meta_ops.run_setup_sweep(root, live_url_check=live), ctx)


get_sweep.short = True


@route_post("desk/meta-ops/sweep", role="editor", write=False)
def post_sweep(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    body = body or {}
    live = bool(body.get("live_url_check"))
    max_urls = int(body.get("max_live_urls") or 12)
    return _maybe_scrub(
        meta_ops.run_setup_sweep(root, live_url_check=live, max_live_urls=max(1, min(30, max_urls))),
        ctx,
    )


@route_get("desk/meta-ops/creative-read")
def get_creative_read(root: Path, q: dict, ctx: dict) -> dict[str, Any]:
    q = q or {}
    scope = str(q.get("scope") or "all").strip().lower()
    if scope not in ("all", "prospecting"):
        scope = "all"
    tc = _opt_float(q.get("target_cpa"))
    return _maybe_scrub(meta_ops.run_weekly_creative_read(root, scope=scope, target_cpa_override=tc), ctx)


get_creative_read.short = True


@route_post("desk/meta-ops/creative-read/stress-test", role="editor", write=False)
def post_stress_test(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    body = body or {}
    scope = str(body.get("scope") or "all").strip().lower()
    if scope not in ("all", "prospecting"):
        scope = "all"
    tc = _opt_float(body.get("target_cpa"))
    return _maybe_scrub(meta_ops.stress_test_creative_read(root, scope=scope, target_cpa_override=tc), ctx)


@route_get("desk/meta-ops/concepts")
def get_concepts(root: Path, q: dict, ctx: dict) -> dict[str, Any]:
    q = q or {}
    days = int(q.get("days") or 28)
    return _maybe_scrub(meta_ops.run_concept_sort(root, days=days), ctx)


get_concepts.short = True


@route_post("desk/meta-ops/concepts/save", role="editor", write=True)
def post_concepts_save(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    body = body or {}
    days = int(body.get("days") or 28)
    return _maybe_scrub(meta_ops.save_concept_map(root, days=days), ctx)


@route_get("desk/meta-ops/diagnose")
def get_diagnose(root: Path, q: dict, ctx: dict) -> dict[str, Any]:
    q = q or {}
    days = int(q.get("days") or 7)
    return _maybe_scrub(meta_ops.run_drop_diagnosis(root, mode="guided", days=days), ctx)


get_diagnose.short = True


@route_post("desk/meta-ops/diagnose", role="editor", write=False)
def post_diagnose(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    body = body or {}
    mode = str(body.get("mode") or "guided").strip().lower()
    if mode not in ("guided", "hypotheses"):
        mode = "guided"
    days = int(body.get("days") or 7)
    hyps = body.get("hypotheses") if isinstance(body.get("hypotheses"), list) else None
    return _maybe_scrub(meta_ops.run_drop_diagnosis(root, mode=mode, days=days, hypotheses=hyps), ctx)


@route_get("desk/meta-ops/draft/rules")
def get_draft_rules(root: Path, q: dict, ctx: dict) -> dict[str, Any]:
    data = meta_ops.get_account_build_rules(root)
    data["saved_drafts"] = meta_ops.list_saved_drafts(root)
    return _maybe_scrub(data, ctx)


get_draft_rules.short = True


@route_post("desk/meta-ops/draft/learn", role="editor", write=True)
def post_draft_learn(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    data = meta_ops.learn_account_sop(root, save=True)
    data["saved_drafts"] = meta_ops.list_saved_drafts(root)
    return _maybe_scrub(data, ctx)


@route_post("desk/meta-ops/draft/plan", role="editor", write=False)
def post_draft_plan(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    return _maybe_scrub(meta_ops.plan_draft_campaign(root, body or {}), ctx)


@route_post("desk/meta-ops/draft/build", role="editor", write=True)
def post_draft_build(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    by = str((ctx or {}).get("by") or "operator")
    data = meta_ops.build_draft_campaign(root, body or {}, by=by)
    data["saved_drafts"] = meta_ops.list_saved_drafts(root)
    return _maybe_scrub(data, ctx)


@route_post("desk/meta-ops/adapt", role="editor", write=False)
def post_adapt(root: Path, body: dict, ctx: dict) -> dict[str, Any]:
    return _maybe_scrub(meta_ops.build_adaptation_brief(root, body or {}), ctx)
