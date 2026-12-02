"""Console desk routes for Google Ads Media Buying Desk (PRD-06, T7.3).

Routes:
  GET  /api/desk/google/state
  GET  /api/desk/google/overview?from=&to=&revenue_mode=platform|overall
  POST /api/desk/google/connect                (owner)
  POST /api/desk/google/import_csv             (editor)
  POST /api/desk/google/sync                   (editor)
  GET  /api/desk/google/keywords
  POST /api/desk/google/keywords/blueprint     (editor)
  POST /api/desk/google/keywords/negatives     (editor)
  GET  /api/desk/google/keywords/negatives.csv
  POST /api/desk/google/keywords/to_creative   (editor)
  GET  /api/desk/google/audit
  POST /api/desk/google/audit/optimize_titles  (editor)
  POST /api/desk/google/audit/headlines        (editor)
"""

from __future__ import annotations

import base64
import binascii
from datetime import date
from pathlib import Path
from typing import Any

from core.console import access
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import google_ads_desk


def _opt_date(val: Any, name: str) -> str | None:
    s = str(val or "").strip()
    if not s:
        return None
    try:
        date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"{name} must be yyyy-mm-dd") from None
    return s


def _scrub_overview_for_viewer(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    sc = out.get("store_context")
    if isinstance(sc, dict):
        sc_copy = dict(sc)
        for k in ("store_gross_profit", "gross_margin_ratio", "gross_margin_source", "breakeven_roas"):
            sc_copy.pop(k, None)
        out["store_context"] = sc_copy
    return access.scrub(out)


def _scrub_audit_for_viewer(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    bg = out.get("bidding_guardrails")
    if isinstance(bg, dict):
        bg_copy = dict(bg)
        for k in (
            "gross_margin_ratio",
            "gross_margin_pct",
            "gross_margin_source",
            "breakeven_roas",
            "cold_start_target_roas",
            "recommended_target_roas",
            "max_cpc_cap_estimate",
        ):
            bg_copy.pop(k, None)
        bg_copy["rationale"] = "Margin-backed tROAS guardrails are hidden because costs and profit are private."
        bg_copy["max_cpc_cap_guidance"] = "Max CPC margin guidance is hidden because costs and profit are private."
        out["bidding_guardrails"] = bg_copy

    gates = []
    for g in out.get("scaling_gates") or []:
        if isinstance(g, dict) and g.get("id") == "bid_strategy_maturity":
            g2 = dict(g)
            g2["detail"] = "Bid strategy readiness checked (margin details hidden)."
            gates.append(g2)
        else:
            gates.append(g)
    out["scaling_gates"] = gates
    return access.scrub(out)


# ------------------------------------------------------------------ Overview & Connection

@route_get("desk/google/state")
def get_state(root: Path, q: dict, ctx: dict) -> dict:
    return google_ads_desk.get_connection_status(root)


get_state.nocache = True


@route_get("desk/google/overview")
def get_overview(root: Path, q: dict, ctx: dict) -> dict:
    q = q or {}
    ctx = ctx or {}
    frm = _opt_date(q.get("from"), "from")
    to = _opt_date(q.get("to"), "to")
    revenue_mode = str(q.get("revenue_mode") or "platform").strip().lower()
    data = google_ads_desk.get_overview(root, frm=frm, to=to, revenue_mode=revenue_mode)
    if ctx.get("nomoney"):
        return _scrub_overview_for_viewer(data)
    return data


get_overview.nocache = True


@route_post("desk/google/connect", role="owner", write=True)
def post_connect(root: Path, body: dict, ctx: dict) -> dict:
    return google_ads_desk.save_google_connection(root, body or {})


@route_post("desk/google/import_csv", role="editor", write=True)
def post_import_csv(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    kind = str(body.get("kind") or "").strip().lower()
    if not kind:
        raise ValueError("Missing field: kind")
    csv_text = body.get("csv_text")
    if csv_text is None:
        csv_text = body.get("content_text") or body.get("csv") or body.get("data")
    if csv_text is None and body.get("content_b64"):
        b64 = str(body["content_b64"]).strip()
        if "," in b64 and b64.lower().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            csv_text = base64.b64decode(b64, validate=True).decode("utf-8", errors="replace")
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Invalid base64 CSV payload") from exc
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("Missing field: csv_text")
    return google_ads_desk.import_google_csv(root, kind, csv_text)


@route_post("desk/google/sync", role="editor", write=True)
def post_sync(root: Path, body: dict, ctx: dict) -> dict:
    return google_ads_desk.sync_google_ads(root)


# ------------------------------------------------------------------ Keywords, Blueprint & Negatives

@route_get("desk/google/keywords")
def get_keywords(root: Path, q: dict, ctx: dict) -> dict:
    return google_ads_desk.get_keywords_state(root)


get_keywords.nocache = True


@route_post("desk/google/keywords/blueprint", role="editor", write=True)
def post_keywords_blueprint(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    product = str(body.get("product") or "").strip() or None
    focus = str(body.get("focus") or "").strip()
    return google_ads_desk.generate_keyword_blueprint(root, product=product, focus=focus)


@route_post("desk/google/keywords/negatives", role="editor", write=True)
def post_keywords_negatives(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    items = body.get("items") if "items" in body else body.get("negatives")
    if not isinstance(items, list):
        raise ValueError("Missing field: items (list of negative keyword objects)")
    return google_ads_desk.save_negative_keywords(root, items)


@route_get("desk/google/keywords/negatives.csv")
def get_keywords_negatives_csv(root: Path, q: dict, ctx: dict) -> tuple[bytes, str, str]:
    return google_ads_desk.export_negatives_csv(root)


get_keywords_negatives_csv.nocache = True


@route_post("desk/google/keywords/to_creative", role="editor", write=True)
def post_keywords_to_creative(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    query = str(body.get("query") or body.get("search_term") or "").strip()
    if not query:
        raise ValueError("Missing field: query")
    tier = str(body.get("tier") or "tier2_comparison").strip()
    product = str(body.get("product") or "").strip() or None
    return google_ads_desk.send_objection_to_creative(root, query=query, tier=tier, product=product)


# ------------------------------------------------------------------ Audit: Feed Titles, Headlines & Bidding Guardrails

@route_get("desk/google/audit")
def get_audit(root: Path, q: dict, ctx: dict) -> dict:
    ctx = ctx or {}
    data = google_ads_desk.get_audit_state(root)
    if ctx.get("nomoney"):
        return _scrub_audit_for_viewer(data)
    return data


get_audit.nocache = True


@route_post("desk/google/audit/optimize_titles", role="editor", write=True)
def post_audit_optimize_titles(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    vertical = str(body.get("vertical") or "general").strip().lower()
    return google_ads_desk.optimize_product_titles(root, vertical=vertical)


@route_post("desk/google/audit/headlines", role="editor", write=True)
def post_audit_headlines(root: Path, body: dict, ctx: dict) -> dict:
    body = body or {}
    return google_ads_desk.analyze_past_headlines(
        root,
        headlines=body.get("headlines"),
        descriptions=body.get("descriptions"),
        bidding_keywords=body.get("bidding_keywords") or body.get("keywords"),
    )
