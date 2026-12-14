"""Unified 10x OS Hub routes (PRD 17 Stages 10, 26, 27, 28, 29).

Provides:
  Stage 10: Unified Campaign & Brand Structure Explorer
    GET  desk/os/structure           Brand -> Funnel Stage -> Campaign -> Ad Set -> Format -> Ad tree
    POST desk/os/structure/action    Queue inline pause/scale/clone action from structure tree
  Stage 26: Inline Editable Configs Everywhere (+ .bak Rollback)
    GET  desk/control/configs        List editable YAML/JSON brand configs & backups
    POST desk/control/configs/save   Validate & save structured config (with .bak + audit entry)
    POST desk/control/configs/rollback Restore most recent .bak snapshot
  Stage 27: Agency Multi-Brand Command Matrix
    GET  desk/os/agency-matrix       Portfolio health per brand from files already on disk (no pulls). Totals are per
                                     currency; the pending count is the Board's waiting cards. Cached until a brand's
                                     warehouse, run or health files change.
  Stage 28: Brand Setup Wizard (PRD 21 T13: the one add-brand flow)
    POST desk/os/onboard             Create the brand (core.pack.setup.create_brand_from_ui), save the real cost answers
                                     (COGS sheet, gold rate, prepaid discount, break-even ROAS). Never starts the agent loop.
  Stage 29: Immutable Audit Trail & 1-Click Undo Time-Machine
    GET  desk/control/audit          Recent config, .env, MCP, guardrail & agent mutations with diffs
    POST desk/control/audit/undo     Revert a reversible mutation to its recorded `before` state
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.memory import read_scope

SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,36}$")

EDITABLE_CONFIGS: dict[str, dict[str, str]] = {
    "workspace.yaml": {"path": "workspace.yaml", "label": "Workspace & Brand Identity", "hint": "Brand name, currency, timezone, store URL, and break-even margin targets."},
    "connections.yaml": {"path": "config/connections.yaml", "label": "Data Connections", "hint": "Configured source routes (Meta, Google, Store, Shiprocket, GA4)."},
    "tuning.yaml": {"path": "config/tuning.yaml", "label": "Agent Guardrails & Tuning", "hint": "Budget caps, ROAS floors, autonomy guardrails, and dry-run vs live publish mode."},
    "approvals.yaml": {"path": "config/approvals.yaml", "label": "Approval Rules", "hint": "Who must approve spend deltas, pauses, and launches."},
    "founder.yaml": {"path": "config/founder.yaml", "label": "Founder P&L & Targets", "hint": "Monthly revenue targets, fixed overhead, and margin assumptions."},
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _audit_path(root: Path) -> Path:
    return root / "outputs" / "console" / "control_audit.jsonl"


def record_audit(
    root: Path,
    *,
    actor: str = "owner",
    kind: str,
    target: str,
    summary: str,
    before: Any = None,
    after: Any = None,
    rollback: dict | None = None,
) -> dict:
    """Append an immutable audit record with optional reversible rollback spec."""
    entry = {
        "id": f"aud_{uuid.uuid4().hex[:10]}",
        "at": _now_iso(),
        "actor": actor or "owner",
        "kind": kind,
        "target": target,
        "summary": summary,
        "before": before,
        "after": after,
        "rollback": rollback,
        "reverted": False,
    }
    p = _audit_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    return entry


def read_audit(root: Path, limit: int = 80) -> list[dict]:
    p = _audit_path(root)
    if not p.exists():
        return []
    rows: list[dict] = []
    reverted_ids: set[str] = set()
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("kind") == "undo" and obj.get("target"):
                reverted_ids.add(str(obj["target"]))
            rows.append(obj)
    except OSError:
        return []
    for r in rows:
        if r.get("id") in reverted_ids:
            r["reverted"] = True
    rows.reverse()
    return rows[: max(1, min(200, limit))]


def _classify_funnel(name: str) -> str:
    low = (name or "").lower()
    if any(k in low for k in ("retarget", "rmkt", "bof", "dpa", "cart", "atc", "checkout", "remarket", "retention")):
        return "BOF · Retargeting & Catalog"
    if any(k in low for k in ("mof", "engag", "warm", "video view", "ig ", "social", "consideration")):
        return "MOF · Warm & Engagement"
    return "TOF · Prospecting & Scale"


def _breakeven_roas(root: Path) -> float | None:
    try:
        from core.console import api as _api
        be = _api.breakeven(root)
        if be and float(be) > 1.0:
            return round(float(be), 2)
    except Exception:
        pass
    ws = root / "workspace.yaml"
    if ws.exists():
        try:
            d = yaml.safe_load(ws.read_text(encoding="utf-8")) or {}
            econ = d.get("economics") or {}
            if econ.get("breakeven_roas") and float(econ["breakeven_roas"]) > 1.0:
                return round(float(econ["breakeven_roas"]), 2)
            gm = d.get("gross_margin") or econ.get("gross_margin")
            if gm and float(gm) > 0.05:
                return round(1.0 / float(gm), 2)
        except Exception:
            pass
    return None


_STRUCT_CACHE: dict[tuple, dict] = {}


def clear_cache() -> None:
    _STRUCT_CACHE.clear()


def _file_stamp(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _build_structure(root: Path, days: int = 30, *, active_only: bool = False) -> dict:
    wh = root / "warehouse.duckdb"
    ls_p = root / "outputs" / "console" / "live_status.json"
    ctl_p = root / "outputs" / "act" / "controls.jsonl"
    ws = root / "workspace.yaml"
    cache_key = (
        str(root.resolve()),
        int(days),
        bool(active_only),
        _file_stamp(wh),
        _file_stamp(ls_p),
        _file_stamp(ctl_p),
        _file_stamp(ws),
    )
    hit = _STRUCT_CACHE.get(cache_key)
    if hit is not None:
        return hit
    be_roas = _breakeven_roas(root)
    brand_name = root.name.replace("-", " ").replace("_", " ").title()
    if ws.exists():
        try:
            d = yaml.safe_load(ws.read_text(encoding="utf-8")) or {}
            brand_name = str(d.get("name") or d.get("brand_name") or brand_name)
        except Exception:
            pass

    if not wh.exists():
        return {
            "brand": brand_name,
            "days": days,
            "active_only": active_only,
            "breakeven_roas": be_roas,
            "total_spend": 0.0,
            "total_revenue": 0.0,
            "blended_roas": 0.0,
            "est_profit": 0.0,
            "funnels": [],
            "formats": [],
            "date_from": None,
            "date_to": None,
        }

    raw_camp_status: dict[str, str] = {}
    raw_adset_status: dict[str, str] = {}
    raw_ad_status: dict[str, str] = {}

    con = read_scope.ro(wh)
    try:
        mx = con.execute("SELECT MAX(date) FROM meta_daily_insights").fetchone()
        max_day = mx[0] if mx and mx[0] else None
        if max_day is None:
            return {
                "brand": brand_name,
                "days": days,
                "active_only": active_only,
                "breakeven_roas": be_roas,
                "total_spend": 0.0,
                "total_revenue": 0.0,
                "blended_roas": 0.0,
                "est_profit": 0.0,
                "funnels": [],
                "formats": [],
                "date_from": None,
                "date_to": None,
            }
        start_day = max_day - timedelta(days=max(1, days - 1))

        for tbl, idc, target in (
            ("raw.meta_campaigns", "campaign_id", raw_camp_status),
            ("raw.meta_adsets", "adset_id", raw_adset_status),
            ("raw.meta_ads", "ad_id", raw_ad_status),
        ):
            try:
                for eid, st, eff in con.execute(f"SELECT {idc}, status, effective_status FROM {tbl}").fetchall():
                    if eid is not None:
                        target[str(eid)] = str(eff or st or "").upper()
            except Exception:
                pass

        # Campaign rows
        camp_rows = con.execute(
            """
            SELECT entity_id, MAX(entity_name) AS name,
                   SUM(spend) AS spend, SUM(purchase_value) AS rev, SUM(purchases) AS orders,
                   SUM(impressions) AS impr, SUM(link_clicks) AS clicks
            FROM meta_daily_insights
            WHERE level = 'campaign' AND date BETWEEN ? AND ?
            GROUP BY entity_id
            HAVING SUM(spend) > 0
            ORDER BY spend DESC
            LIMIT 80
            """,
            [start_day, max_day],
        ).fetchall()

        adset_rows = con.execute(
            """
            SELECT entity_id, MAX(entity_name) AS name, MAX(campaign_id) AS campaign_id,
                   SUM(spend) AS spend, SUM(purchase_value) AS rev, SUM(purchases) AS orders
            FROM meta_daily_insights
            WHERE level = 'adset' AND date BETWEEN ? AND ?
            GROUP BY entity_id
            HAVING SUM(spend) > 0
            ORDER BY spend DESC
            LIMIT 240
            """,
            [start_day, max_day],
        ).fetchall()

        ad_rows = con.execute(
            """
            SELECT d.entity_id, MAX(d.entity_name) AS name, MAX(d.adset_id) AS adset_id,
                   MAX(d.campaign_id) AS campaign_id,
                   COALESCE(MAX(c.format), 'Unknown') AS fmt,
                   SUM(d.spend) AS spend, SUM(d.purchase_value) AS rev, SUM(d.purchases) AS orders,
                   SUM(d.impressions) AS impr, SUM(d.video_3s_plays) AS v3s, SUM(d.thruplays) AS thru
            FROM meta_daily_insights d
            LEFT JOIN meta_creatives c ON c.ad_id = d.entity_id
            WHERE d.level = 'ad' AND d.date BETWEEN ? AND ?
            GROUP BY d.entity_id
            HAVING SUM(d.spend) > 0
            ORDER BY spend DESC
            LIMIT 400
            """,
            [start_day, max_day],
        ).fetchall()
    finally:
        con.close()

    # Authoritative live status overlay from live_status.json + recent completed owner controls
    from core.console import controls as _controls

    ls = _controls.live_status_data(root)
    ls_camps = {
        str(c.get("id")): str(c.get("effective_status") or c.get("status") or "ACTIVE").upper()
        for c in ((ls or {}).get("campaigns") or [])
        if c.get("id")
    }
    ls_adsets = {
        str(a.get("id")): str(a.get("effective_status") or a.get("status") or "ACTIVE").upper()
        for a in ((ls or {}).get("adsets") or [])
        if a.get("id")
    }
    ls_ads = {
        str(a.get("id")): str(a.get("effective_status") or a.get("status") or "ACTIVE").upper()
        for a in ((ls or {}).get("ads") or [])
        if a.get("id")
    }
    has_live_camps = isinstance(ls, dict) and isinstance(ls.get("campaigns"), list)
    has_live_adsets = isinstance(ls, dict) and isinstance(ls.get("adsets"), list)
    has_live_ads = isinstance(ls, dict) and isinstance(ls.get("ads"), list)

    ls_at = str((ls or {}).get("as_of") or "")
    recent_overrides: dict[tuple[str, str], str] = {}
    for ctl in _controls.controls(root, 100)[::-1]:
        if ctl.get("dry_run") or ctl.get("status") != "done":
            continue
        if ls_at and str(ctl.get("at") or "") < ls_at[:19]:
            continue
        lv, eid, act = str(ctl.get("level") or ""), str(ctl.get("entity_id") or ""), str(ctl.get("action") or "")
        if lv and eid:
            if act == "pause":
                recent_overrides[(lv, eid)] = "PAUSED"
            elif act == "restart":
                recent_overrides[(lv, eid)] = "ACTIVE"

    def _status_for(level: str, eid: str) -> str:
        eid_s = str(eid)
        if (level, eid_s) in recent_overrides:
            return recent_overrides[(level, eid_s)]
        if level == "campaign":
            if has_live_camps:
                return ls_camps.get(eid_s, "PAUSED")
            return raw_camp_status.get(eid_s, "UNKNOWN")
        if level == "adset":
            if has_live_adsets:
                return ls_adsets.get(eid_s, "PAUSED")
            return raw_adset_status.get(eid_s, "UNKNOWN")
        if has_live_ads:
            return ls_ads.get(eid_s, "PAUSED")
        return raw_ad_status.get(eid_s, "UNKNOWN")

    if active_only:
        camp_rows = [r for r in camp_rows if _status_for("campaign", str(r[0])) == "ACTIVE"]
        active_cids = {str(r[0]) for r in camp_rows}
        adset_rows = [r for r in adset_rows if str(r[2] or "") in active_cids]
        ad_rows = [r for r in ad_rows if str(r[3] or "") in active_cids]

    gm = (1.0 / be_roas) if (be_roas and be_roas > 0) else 0.0

    def _health(roas: float, spend: float) -> str:
        if spend <= 0:
            return "off"
        if not be_roas or be_roas <= 0:
            return "warn"
        if roas >= be_roas * 1.15:
            return "ok"
        if roas >= be_roas * 0.88:
            return "warn"
        return "broken"

    total_spend = sum(float(r[2] or 0) for r in camp_rows)
    total_rev = sum(float(r[3] or 0) for r in camp_rows)
    if total_spend <= 0 and ad_rows:
        total_spend = sum(float(r[5] or 0) for r in ad_rows)
        total_rev = sum(float(r[6] or 0) for r in ad_rows)

    ads_by_adset: dict[str, list[dict]] = {}
    fmt_agg: dict[str, dict[str, float]] = {}
    for r in ad_rows:
        aid, aname, asid, cid, fmt_name, sp, rv, ord_, impr, v3s, thru = r
        sp_f, rv_f = float(sp or 0), float(rv or 0)
        roas = round(rv_f / sp_f, 2) if sp_f > 0 else 0.0
        prof = round(rv_f * gm - sp_f, 2)
        fmt_clean = (fmt_name or "Unknown").strip() or "Unknown"
        hook_rate = round(float(v3s or 0) / float(impr), 4) if impr and float(impr) > 0 and v3s else None
        ad_st = _status_for("ad", str(aid))
        ad_obj = {
            "id": str(aid),
            "name": str(aname or aid),
            "status": ad_st,
            "is_active": ad_st == "ACTIVE",
            "format": fmt_clean,
            "spend": round(sp_f, 2),
            "revenue": round(rv_f, 2),
            "purchases": round(float(ord_ or 0), 1),
            "roas": roas,
            "profit": prof,
            "spend_share": round(sp_f / total_spend, 4) if total_spend > 0 else 0.0,
            "health": _health(roas, sp_f),
            "hook_rate": hook_rate,
            "campaign_id": str(cid or ""),
        }
        ads_by_adset.setdefault(str(asid or cid or ""), []).append(ad_obj)
        fa = fmt_agg.setdefault(fmt_clean, {"spend": 0.0, "revenue": 0.0, "count": 0.0})
        fa["spend"] += sp_f
        fa["revenue"] += rv_f
        fa["count"] += 1

    adsets_by_camp: dict[str, list[dict]] = {}
    for r in adset_rows:
        asid, asname, cid, sp, rv, ord_ = r
        sp_f, rv_f = float(sp or 0), float(rv or 0)
        roas = round(rv_f / sp_f, 2) if sp_f > 0 else 0.0
        prof = round(rv_f * gm - sp_f, 2)
        children = ads_by_adset.get(str(asid), [])[:15]
        fmt_counts: dict[str, int] = {}
        for c in children:
            fmt_counts[c["format"]] = fmt_counts.get(c["format"], 0) + 1
        top_fmt = max(fmt_counts, key=fmt_counts.get) if fmt_counts else "Mixed"
        as_st = _status_for("adset", str(asid))
        adsets_by_camp.setdefault(str(cid or ""), []).append({
            "id": str(asid),
            "name": str(asname or asid),
            "status": as_st,
            "is_active": as_st == "ACTIVE",
            "dominant_format": top_fmt,
            "spend": round(sp_f, 2),
            "revenue": round(rv_f, 2),
            "purchases": round(float(ord_ or 0), 1),
            "roas": roas,
            "profit": prof,
            "spend_share": round(sp_f / total_spend, 4) if total_spend > 0 else 0.0,
            "health": _health(roas, sp_f),
            "ads": children,
        })

    funnels_map: dict[str, dict] = {}
    for r in camp_rows:
        cid, cname, sp, rv, ord_, impr, clicks = r
        sp_f, rv_f = float(sp or 0), float(rv or 0)
        roas = round(rv_f / sp_f, 2) if sp_f > 0 else 0.0
        prof = round(rv_f * gm - sp_f, 2)
        stage = _classify_funnel(str(cname or ""))
        camp_st = _status_for("campaign", str(cid))
        camp_obj = {
            "id": str(cid),
            "name": str(cname or cid),
            "status": camp_st,
            "is_active": camp_st == "ACTIVE",
            "spend": round(sp_f, 2),
            "revenue": round(rv_f, 2),
            "purchases": round(float(ord_ or 0), 1),
            "roas": roas,
            "profit": prof,
            "spend_share": round(sp_f / total_spend, 4) if total_spend > 0 else 0.0,
            "health": _health(roas, sp_f),
            "adsets": adsets_by_camp.get(str(cid), [])[:12],
        }
        fobj = funnels_map.setdefault(stage, {"stage": stage, "spend": 0.0, "revenue": 0.0, "profit": 0.0, "campaigns": []})
        fobj["spend"] += sp_f
        fobj["revenue"] += rv_f
        fobj["profit"] += prof
        fobj["campaigns"].append(camp_obj)

    funnels: list[dict] = []
    for stage in ("TOF · Prospecting & Scale", "MOF · Warm & Engagement", "BOF · Retargeting & Catalog"):
        fobj = funnels_map.get(stage)
        if not fobj:
            continue
        sp_f, rv_f = fobj["spend"], fobj["revenue"]
        roas = round(rv_f / sp_f, 2) if sp_f > 0 else 0.0
        funnels.append({
            "stage": stage,
            "spend": round(sp_f, 2),
            "revenue": round(rv_f, 2),
            "profit": round(fobj["profit"], 2),
            "roas": roas,
            "spend_share": round(sp_f / total_spend, 4) if total_spend > 0 else 0.0,
            "health": _health(roas, sp_f),
            "campaign_count": len(fobj["campaigns"]),
            "campaigns": fobj["campaigns"],
        })

    formats = []
    for fname, d in sorted(fmt_agg.items(), key=lambda kv: kv[1]["spend"], reverse=True):
        sp_f, rv_f = d["spend"], d["revenue"]
        roas = round(rv_f / sp_f, 2) if sp_f > 0 else 0.0
        formats.append({
            "format": fname,
            "ads": int(d["count"]),
            "spend": round(sp_f, 2),
            "revenue": round(rv_f, 2),
            "roas": roas,
            "profit": round(rv_f * gm - sp_f, 2),
            "health": _health(roas, sp_f),
        })

    out = {
        "brand": brand_name,
        "days": days,
        "active_only": active_only,
        "date_from": str(start_day),
        "date_to": str(max_day),
        "breakeven_roas": be_roas,
        "total_spend": round(total_spend, 2),
        "total_revenue": round(total_rev, 2),
        "blended_roas": round(total_rev / total_spend, 2) if total_spend > 0 else 0.0,
        "est_profit": round(total_rev * gm - total_spend, 2),
        "funnels": funnels,
        "formats": formats,
    }
    if len(_STRUCT_CACHE) > 24:
        _STRUCT_CACHE.clear()
    _STRUCT_CACHE[cache_key] = out
    return out


@route_get("desk/os/structure")
def os_structure(root: Path, q: dict, ctx: dict) -> dict:
    try:
        days = max(1, min(365, int(q.get("days") or 30)))
    except ValueError:
        days = 30
    active_only = str(q.get("active_only") or "").strip().lower() in ("1", "true", "yes")
    return _build_structure(root, days=days, active_only=active_only)


@route_post("desk/os/structure/action", role="owner", write=True)
def os_structure_action(root: Path, body: dict, ctx: dict) -> dict:
    entity_id = str(body.get("entity_id") or "").strip()
    entity_name = str(body.get("entity_name") or entity_id).strip()
    level = str(body.get("level") or "campaign").strip().lower()
    action = str(body.get("action") or "pause").strip().lower()
    if not entity_id or action not in ("pause", "scale", "clone"):
        raise ValueError("Provide valid entity_id and action (pause|scale|clone).")

    # Direct Meta MCP pause: route straight through core.console.controls.create (zero-LLM Direct MCP when connected)
    if action == "pause" and level in ("campaign", "adset", "ad") and entity_id.isdigit():
        from core.console import controls as _controls
        t = _controls.create(
            root,
            {
                "level": level,
                "entity_id": entity_id,
                "action": "pause",
                "why": str(body.get("why") or f"Paused {level} '{entity_name}' directly from console"),
            },
            by=str(ctx.get("by") or "owner"),
        )
        record_audit(
            root,
            actor=ctx.get("by", "owner"),
            kind="structure_action",
            target=f"{level}:{entity_id}",
            summary=f"Direct pause on {level} '{entity_name}' ({t.get('status')})",
            before={"status": t.get("status_before") or "ACTIVE"},
            after={"status": "PAUSED", "ticket_id": t.get("ticket_id")},
        )
        return {
            "ok": True,
            "ticket": t,
            "ticket_id": t.get("ticket_id"),
            "status": t.get("status"),
            "dry_run": bool(t.get("dry_run")),
            "result": t.get("result") or "",
            "message": t.get("result") or f"Paused {entity_name}.",
        }

    queue_path = root / "outputs" / "console" / "structure_queue.jsonl"
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    ticket = {
        "id": f"str_{uuid.uuid4().hex[:8]}",
        "at": _now_iso(),
        "entity_id": entity_id,
        "entity_name": entity_name,
        "level": level,
        "action": action,
        "status": "queued_for_approval",
        "actor": ctx.get("by", "owner"),
    }
    with queue_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ticket) + "\n")

    record_audit(
        root,
        actor=ctx.get("by", "owner"),
        kind="structure_action",
        target=f"{level}:{entity_id}",
        summary=f"Queued {action} on {level} '{entity_name}'",
        before={"status": "active"},
        after={"status": "queued", "action": action},
    )
    return {"ok": True, "ticket": ticket, "message": f"Queued {action} for {entity_name}."}


# ---------- Stage 26: Inline Editable Configs Everywhere ----------

def _resolve_cfg(root: Path, name: str) -> Path:
    if name not in EDITABLE_CONFIGS:
        raise ValueError(f"Config '{name}' is not in editable catalog.")
    return root / EDITABLE_CONFIGS[name]["path"]


@route_get("desk/control/configs")
def control_configs(root: Path, q: dict, ctx: dict) -> dict:
    items = []
    for name, meta in EDITABLE_CONFIGS.items():
        p = root / meta["path"]
        bak = p.with_name(p.name + ".bak")
        parsed: Any = {}
        raw = ""
        if p.exists():
            raw = p.read_text(encoding="utf-8", errors="replace")
            try:
                parsed = yaml.safe_load(raw) or {}
            except Exception:
                parsed = {}
        items.append({
            "name": name,
            "label": meta["label"],
            "hint": meta["hint"],
            "exists": p.exists(),
            "has_backup": bak.exists(),
            "data": parsed if isinstance(parsed, dict) else {},
            "raw": raw,
            "updated_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds") if p.exists() else None,
        })
    return {"configs": items}


@route_post("desk/control/configs/save", role="owner", write=True)
def control_configs_save(root: Path, body: dict, ctx: dict) -> dict:
    name = str(body.get("name") or "").strip()
    p = _resolve_cfg(root, name)
    raw = body.get("raw")
    data = body.get("data")
    if isinstance(raw, str):
        parsed = yaml.safe_load(raw)
        if parsed is None:
            parsed = {}
        if not isinstance(parsed, dict):
            raise ValueError("YAML root must be a mapping/object.")
        text = raw.rstrip("\n") + "\n"
    elif isinstance(data, dict):
        parsed = data
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    else:
        raise ValueError("Provide either 'raw' YAML text or 'data' object.")

    before_raw = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        shutil.copy2(p, p.with_name(p.name + ".bak"))
    p.write_text(text, encoding="utf-8")

    audit = record_audit(
        root,
        actor=ctx.get("by", "owner"),
        kind="config_save",
        target=name,
        summary=f"Updated {name} inline in Control Plane",
        before={"raw_len": len(before_raw)},
        after={"raw_len": len(text), "keys": list(parsed.keys())[:12]},
        rollback={"type": "file_restore", "path": EDITABLE_CONFIGS[name]["path"], "content": before_raw},
    )
    return {"ok": True, "name": name, "audit_id": audit["id"], "has_backup": True}


@route_post("desk/control/configs/rollback", role="owner", write=True)
def control_configs_rollback(root: Path, body: dict, ctx: dict) -> dict:
    name = str(body.get("name") or "").strip()
    p = _resolve_cfg(root, name)
    bak = p.with_name(p.name + ".bak")
    if not bak.exists():
        raise ValueError(f"No .bak snapshot found for {name}.")
    current = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    restored = bak.read_text(encoding="utf-8", errors="replace")
    p.write_text(restored, encoding="utf-8")
    record_audit(
        root,
        actor=ctx.get("by", "owner"),
        kind="config_rollback",
        target=name,
        summary=f"Rolled back {name} to previous .bak snapshot",
        before={"raw_len": len(current)},
        after={"raw_len": len(restored)},
    )
    return {"ok": True, "name": name, "message": f"Restored {name} from backup."}


# ---------- Stage 27: Agency Multi-Brand Command Matrix ----------

_MATRIX_FILES = ("warehouse.duckdb", "workspace.yaml", ".env", "config/mcp_servers.json",
                 "outputs/act/daily_run.json", "outputs/board/board.json")


def _matrix_sig(brands: list[Path]) -> str:
    """What the matrix depends on: each brand's files and their modified times. Same signature = same answer."""
    parts: list[str] = []
    for b in brands:
        for rel in _MATRIX_FILES:
            f = b / rel
            try:
                parts.append(f"{b.name}/{rel}:{int(f.stat().st_mtime)}")
            except OSError:
                parts.append(f"{b.name}/{rel}:-")
    return "|".join(parts)


def _waiting_cards(brand: Path) -> int:
    """Cards waiting for a yes: the Board when it is there, else the Action Queue's ask-owner tickets. Never the old
    Agent OS daily loop (its list went stale and over-counted)."""
    try:
        from core.orchestrator import board as board_mod   # PRD 21 T1 (Builder A); optional until it lands
        fn = getattr(board_mod, "waiting_count", None) or getattr(board_mod, "pending_count", None)
        if callable(fn):
            return int(fn(brand) or 0)
    except Exception:
        pass
    run_p = brand / "outputs" / "act" / "daily_run.json"
    if not run_p.exists():
        return 0
    try:
        run = json.loads(run_p.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return 0
    return sum(1 for r in (run.get("tickets") or []) if isinstance(r, dict) and r.get("route") == "ask_owner")


def _brand_row(child: Path, root: Path) -> dict:
    b_name = child.name.replace("-", " ").replace("_", " ").title()
    currency = "INR"
    ws = child / "workspace.yaml"
    if ws.exists():
        try:
            w = yaml.safe_load(ws.read_text(encoding="utf-8")) or {}
            b_name = str(w.get("name") or w.get("brand_name") or b_name)
            currency = str(w.get("currency") or currency).upper()
        except (OSError, yaml.YAMLError):
            pass

    spend_30d = 0.0
    rev_30d = 0.0
    last_day = None
    wh = child / "warehouse.duckdb"
    if wh.exists():
        try:
            con = read_scope.ro(wh)
            try:
                mx = con.execute("SELECT MAX(date) FROM meta_daily_insights WHERE level='account'").fetchone()
                if mx and mx[0]:
                    last_day = str(mx[0])
                    s_day = mx[0] - timedelta(days=29)
                    row = con.execute(
                        "SELECT COALESCE(SUM(spend),0), COALESCE(SUM(purchase_value),0) FROM meta_daily_insights WHERE level='account' AND date BETWEEN ? AND ?",
                        [s_day, mx[0]],
                    ).fetchone()
                    if row:
                        spend_30d = float(row[0] or 0)
                        rev_30d = float(row[1] or 0)
            finally:
                con.close()
        except Exception:
            pass

    broken = 0
    try:
        from core.console import control_plane_routes as cpr
        broken = int(cpr.scan_health(child).get("broken_count") or 0)
    except Exception:
        pass

    meta_roas = round(rev_30d / spend_30d, 2) if spend_30d > 0 else 0.0
    status = "broken" if broken > 0 else ("ok" if spend_30d > 0 else "warn")
    return {
        "id": child.name,
        "name": b_name,
        "currency": currency,
        "active": child.resolve() == root.resolve(),
        "spend_30d": round(spend_30d, 2),
        "revenue_30d": round(rev_30d, 2),
        "roas_30d": meta_roas,          # Meta-reported purchase value / Meta spend over the brand's last 30 synced days
        "roas_basis": "meta_reported",
        "last_synced": last_day,
        "broken_count": broken,
        "pending_actions": _waiting_cards(child),
        "status": status,
    }


@route_get("desk/os/agency-matrix")
def os_agency_matrix(root: Path, q: dict, ctx: dict) -> dict:
    """Reads only what each brand already has on disk: opening the screen never pulls from Meta or the store. The
    answer is cached in outputs/console/agency_matrix.json and rebuilt only when a brand's files changed."""
    # Brand wall: non-owner roles only see the active brand, never sibling client workspaces
    c = ctx or {}
    who = c.get("who") if isinstance(c.get("who"), dict) else {}
    role = c.get("role") or who.get("role")
    owner_scope = role is None or role == "owner"
    clients_dir = root.parent if root.parent.name == "clients" else (root / "clients")
    candidates = [child for child in sorted(clients_dir.iterdir())] if (owner_scope and clients_dir.is_dir()) else [root]
    brand_dirs = [
        child for child in candidates
        if child.is_dir() and not child.name.startswith((".", "_"))
        and ((child / "workspace.yaml").exists() or (child / "warehouse.duckdb").exists())
    ]

    sig = f"{root.resolve()}|{owner_scope}|{_matrix_sig(brand_dirs)}"
    cache_p = root / "outputs" / "console" / "agency_matrix.json"
    fresh = str((q or {}).get("fresh") or "").lower() in ("1", "true", "yes")
    if not fresh and cache_p.exists():
        try:
            hit = json.loads(cache_p.read_text(encoding="utf-8"))
            if hit.get("sig") == sig and isinstance(hit.get("data"), dict):
                return {**hit["data"], "cached": True}
        except (OSError, ValueError):
            pass

    brands = [_brand_row(child, root) for child in brand_dirs]
    by_cur: dict[str, dict] = {}
    for b in brands:
        t = by_cur.setdefault(b["currency"], {"currency": b["currency"], "brands": 0, "spend_30d": 0.0, "revenue_30d": 0.0})
        t["brands"] += 1
        t["spend_30d"] = round(t["spend_30d"] + b["spend_30d"], 2)
        t["revenue_30d"] = round(t["revenue_30d"] + b["revenue_30d"], 2)
    totals = sorted(by_cur.values(), key=lambda t: -t["brands"])
    one_cur = totals[0]["currency"] if len(totals) == 1 else None
    data = {
        "active_brand": root.name,
        "brand_count": len(brands),
        # Money is never added across currencies: one figure only when every brand uses the same currency.
        "currency": one_cur,
        "totals_by_currency": totals,
        "total_spend_30d": totals[0]["spend_30d"] if one_cur else None,
        "total_revenue_30d": totals[0]["revenue_30d"] if one_cur else None,
        "total_broken": sum(b["broken_count"] for b in brands),
        "total_waiting": sum(b["pending_actions"] for b in brands),
        "built_at": _now_iso(),
        "brands": brands,
    }
    try:
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps({"sig": sig, "data": data}, default=str), encoding="utf-8")
    except OSError:
        pass
    return data


# ---------- Stage 28: Brand Setup Wizard (the one add-brand flow) ----------

def _opt_float(v: Any) -> float | None:
    if v in (None, "", False):
        return None
    try:
        f = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        raise ValueError(f"Expected a number, got {v!r}.") from None
    return f


def _cost_answers(body: dict) -> dict:
    """The real cost questions, validated. Every one is optional; a wrong value is refused, never guessed."""
    out: dict[str, Any] = {}
    sheet = str(body.get("cogs_sheet") or "").strip()
    if sheet:
        if not (sheet.startswith("https://docs.google.com/spreadsheets/") or re.fullmatch(r"[A-Za-z0-9_-]{20,}", sheet)):
            raise ValueError("The COGS sheet should be a Google Sheets link (https://docs.google.com/spreadsheets/...).")
        out["cogs_sheet"] = sheet
    out["jewellery"] = bool(body.get("jewellery"))
    gold = _opt_float(body.get("gold_rate_10g"))
    if gold is not None:
        if not (100 <= gold <= 10_000_000):
            raise ValueError("Gold rate should be the price of 10 g of gold in your currency.")
        out["gold_rate_10g"] = round(gold, 2)
        gd = str(body.get("gold_rate_date") or "").strip() or datetime.now().date().isoformat()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", gd):
            raise ValueError("Gold rate date should look like 2026-12-10.")
        out["gold_rate_date"] = gd
    disc = _opt_float(body.get("prepaid_discount"))
    if disc is not None:
        if disc < 0:
            raise ValueError("Prepaid discount cannot be below zero.")
        out["prepaid_discount"] = round(disc, 2)
        scope = str(body.get("prepaid_discount_scope") or "all_prepaid_orders").strip()
        out["prepaid_discount_scope"] = scope if scope in ("all_prepaid_orders", "kit_orders") else "all_prepaid_orders"
    be = _opt_float(body.get("breakeven_roas"))
    if be is not None:
        if not (1.0 <= be <= 50):
            raise ValueError("Break-even ROAS should be between 1 and 50 (for example 2.5).")
        out["breakeven_roas"] = round(be, 2)
    gm = _opt_float(body.get("gross_margin"))
    if gm is None and body.get("avg_margin_pct") not in (None, ""):
        gm = _opt_float(body.get("avg_margin_pct")) / 100.0
    if gm is not None:
        if gm > 1:
            gm = gm / 100.0
        if not (0.05 <= gm <= 0.95):
            raise ValueError("Gross margin should be between 5% and 95%.")
        out["gross_margin"] = round(gm, 4)
    return out


def _save_cost_answers(ws: Path, brand_name: str, costs: dict, by: str) -> list[str]:
    """Write the cost answers where the rest of the app reads them. Returns the files written."""
    wrote: list[str] = []
    wsy = ws / "workspace.yaml"
    w = (yaml.safe_load(wsy.read_text(encoding="utf-8")) or {}) if wsy.exists() else {}
    econ = dict(w.get("economics") or {}) if isinstance(w.get("economics"), dict) else {}
    for k in ("cogs_sheet", "jewellery", "gold_rate_10g", "gold_rate_date", "prepaid_discount", "prepaid_discount_scope", "breakeven_roas"):
        if k in costs:
            econ[k] = costs[k]
    econ["set_in"] = "brand setup wizard"
    w["economics"] = econ
    # workspace.yaml gross_margin is the day-1 fallback every break-even reader uses until real SKU costs arrive
    if costs.get("gross_margin"):
        w["gross_margin"] = costs["gross_margin"]
    elif costs.get("breakeven_roas"):
        w["gross_margin"] = round(1.0 / costs["breakeven_roas"], 4)
    wsy.write_text(yaml.safe_dump(w, sort_keys=False, allow_unicode=True), encoding="utf-8")
    wrote.append("workspace.yaml")

    # The setup interview's own answers, so Brand setup > Brand details shows them as answered
    answers: dict[str, Any] = {}
    if costs.get("cogs_sheet"):
        answers.update(cogs_source="google_sheet", cogs_sheet=costs["cogs_sheet"])
    elif costs.get("gross_margin"):
        answers.update(cogs_source="margin_estimate", avg_margin_pct=round(costs["gross_margin"] * 100, 1))
    if "prepaid_discount" in costs:
        answers["prepaid_discount"] = costs["prepaid_discount"]
        if costs["prepaid_discount"]:
            answers["prepaid_discount_scope"] = costs.get("prepaid_discount_scope") or "all_prepaid_orders"
    if answers:
        try:
            from core.pack import intake
            intake.record(ws, answers, by=by)
            wrote.append("setup/answers")
        except Exception:
            pass

    # Gold: the rate the COGS sheet was costed at, so profit can re-cost when gold moves (cost index, weekly)
    if costs.get("gold_rate_10g"):
        weekly = ws / "inputs" / "cost_index_weekly.csv"
        if not weekly.exists():
            d = datetime.strptime(costs["gold_rate_date"], "%Y-%m-%d").date()
            monday = d - timedelta(days=d.weekday())
            weekly.parent.mkdir(parents=True, exist_ok=True)
            weekly.write_text(f"week,gold_inr_10g\n{monday.isoformat()},{costs['gold_rate_10g']:g}\n", encoding="utf-8")
            wrote.append("inputs/cost_index_weekly.csv")

    lines = [f"# Economics: {brand_name}", ""]
    if costs.get("cogs_sheet"):
        lines.append(f"- [owner] Product costs (COGS) live in this sheet: {costs['cogs_sheet']}")
    if costs.get("gold_rate_10g"):
        lines.append(f"- [owner] The COGS sheet is costed at gold {costs['gold_rate_10g']:g} per 10 g (rate of {costs['gold_rate_date']}).")
    if "prepaid_discount" in costs:
        scope = "every prepaid order" if costs.get("prepaid_discount_scope") != "kit_orders" else "orders of the main product"
        lines.append(f"- [owner] Prepaid discount outside the store: {costs['prepaid_discount']:g} per order, on {scope}.")
    if costs.get("breakeven_roas"):
        lines.append(f"- [owner] Break-even ROAS the owner works to: {costs['breakeven_roas']:g}x (until SKU costs give the real one).")
    if costs.get("gross_margin"):
        lines.append(f"- [owner] Rough gross margin: {costs['gross_margin'] * 100:g}%.")
    if len(lines) > 2:
        econ_md = ws / "brand_brain" / "09_economics.md"
        econ_md.parent.mkdir(parents=True, exist_ok=True)
        if not econ_md.exists() or "[owner]" not in econ_md.read_text(encoding="utf-8", errors="replace"):
            econ_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
            wrote.append("brand_brain/09_economics.md")
    return wrote


@route_post("desk/os/onboard", role="owner", write=True)
def os_onboard(root: Path, body: dict, ctx: dict) -> dict:
    """The one add-brand flow (PRD 21 T13). Creates the brand folder the same way `core.pack init` does, connects what
    the owner gave, and saves the real cost answers. It does not switch brands (the wizard asks first) and it never
    starts the agent loop: the first sync and the agents start when the owner turns them on."""
    body = body or {}
    raw_slug = str(body.get("slug") or body.get("brand_id") or "").strip().lower()
    brand_name = str(body.get("name") or body.get("brand_name") or "").strip()
    if not raw_slug and brand_name:
        raw_slug = re.sub(r"[^a-z0-9]+", "-", brand_name.lower()).strip("-")[:32]
    if not SAFE_SLUG_RE.match(raw_slug):
        raise ValueError("Brand id must be lowercase letters, digits or hyphens (2 to 36 characters).")
    if not brand_name:
        brand_name = raw_slug.replace("-", " ").title()

    clients_dir = root.parent if root.parent.name == "clients" else (root / "clients")
    target = (clients_dir / raw_slug).resolve()
    if clients_dir.resolve() not in target.parents:
        raise ValueError("Invalid brand directory path.")
    if target.exists():
        raise ValueError(f"A brand with id {raw_slug!r} already exists. Pick another name or id.")
    costs = _cost_answers(body)

    env_in = body.get("env") if isinstance(body.get("env"), dict) else {}
    secrets = {str(k).strip().upper(): str(v).strip() for k, v in {**env_in, **(body.get("secrets") or {})}.items() if str(v or "").strip()}
    store_url = str(body.get("store_url") or body.get("website") or "").strip()
    raw_store_route = str(body.get("store_route") or "csv_drop").strip()
    norm_store_route = "mcp" if raw_store_route == "shopify_mcp" else raw_store_route
    norm_store_platform = (
        "shopify"
        if raw_store_route == "shopify_mcp"
        else (
            (body.get("store_platform") if body.get("store_platform") not in (None, "", "other") else None)
            or ("shopify" if secrets.get("SHOPIFY_ACCESS_TOKEN") or body.get("store_domain") else "unknown")
        )
    )
    create_body = {
        "brand_name": brand_name,
        "brand_id": raw_slug,
        "website": store_url,
        "currency": str(body.get("currency") or "INR").strip().upper()[:3],
        "market": body.get("market"),
        "meta_account_id": str(body.get("meta_account_id") or secrets.get("META_AD_ACCOUNT_ID") or "").strip(),
        "meta_route": body.get("meta_route") or ("api" if secrets.get("META_ACCESS_TOKEN") else "mcp"),
        # core.pack.setup.STORES has no "other": a store we do not know yet is "unknown"
        "store_platform": norm_store_platform,
        "store_route": norm_store_route,
        "store_domain": body.get("store_domain") or secrets.get("SHOPIFY_STORE_DOMAIN") or "",
        "store_api_url": body.get("store_api_url") or "",
        "costs_route": "google_sheet" if costs.get("cogs_sheet") else (body.get("costs_route") or "csv"),
        "cogs_sheet": costs.get("cogs_sheet") or "",
        "shipping_provider": body.get("shipping_provider") or "none",
        "shipping_via": body.get("shipping_via") or "export",
        "secrets": {k: v for k, v in secrets.items() if k != "META_AD_ACCOUNT_ID"},
        "logo_b64": body.get("logo_b64"),
        "logo_ext": body.get("logo_ext"),
    }
    from core.connect import mcp_client
    from core.pack import setup as pack_setup
    from core.pack.agency import Agency
    ag = Agency(clients_dir.parent)
    try:
        was_active = ag.active()
    except Exception:
        was_active = None
    created = pack_setup.create_brand_from_ui(clients_dir.parent, create_body)
    # create_brand_from_ui makes the new brand the active one on disk; the wizard asks before switching, so put the
    # brand the console is showing back until the owner chooses "Open the new brand" (POST /api/brands/switch).
    if was_active and was_active != created.get("brand"):
        try:
            ag.switch(was_active)
        except Exception:
            pass
    ws = clients_dir / str(created["brand"])
    actor = str((ctx or {}).get("by") or "owner")
    wrote = _save_cost_answers(ws, brand_name, costs, actor)
    mcp_client.set_mode(ws, "direct", by=actor)
    mcp_imported = 0
    mcp_paste_raw = str(body.get("mcp_paste") or "").strip()
    if mcp_paste_raw:
        imp = mcp_client.import_from_paste(ws, mcp_paste_raw, scope="brand", by=actor)
        mcp_imported = int(imp.get("count") or 0)

    record_audit(
        root,
        actor=actor,
        kind="brand_onboard",
        target=raw_slug,
        summary=f"Added brand '{brand_name}' ({raw_slug}) with the Brand Setup Wizard",
        after={"slug": raw_slug, "currency": create_body["currency"], "keys_saved": len(created.get("saved_keys") or []),
               "mcp_imported": mcp_imported,
               "costs": sorted(k for k in costs if k != "jewellery")},
    )
    asked = [k for k in ("cogs_sheet", "gold_rate_10g", "prepaid_discount", "breakeven_roas", "gross_margin") if k in costs]
    steps_done = [
        "Brand folder, Brand Brain starter files and Direct MCP mode (zero AI cost) created",
        f"Saved {len(created.get('saved_keys') or [])} keys privately to the brand's .env",
        f"Saved {len(asked)} cost answer{'s' if len(asked) != 1 else ''}" + (f" ({', '.join(a.replace('_', ' ') for a in asked)})" if asked else " (add them later in Brand setup)"),
    ]
    if mcp_imported:
        steps_done.append(f"Imported {mcp_imported} custom MCP server{'s' if mcp_imported != 1 else ''}")
    steps_done.append("Sign in below with 1 click to connect Meta Ads or Shopify MCP right away")
    return {
        "ok": True,
        "brand_id": raw_slug,
        "name": brand_name,
        "saved_keys": created.get("saved_keys") or [],
        "mcp_imported": mcp_imported,
        "costs": costs,
        "wrote": wrote,
        "agent_loop_started": False,
        "steps_completed": steps_done,
    }


# ---------- Stage 29: Immutable Audit Trail & 1-Click Undo Time-Machine ----------

@route_get("desk/control/audit")
def control_audit(root: Path, q: dict, ctx: dict) -> dict:
    try:
        limit = int(q.get("limit") or 60)
    except ValueError:
        limit = 60
    entries = read_audit(root, limit=limit)
    return {"count": len(entries), "entries": entries}


@route_post("desk/control/audit/undo", role="owner", write=True)
def control_audit_undo(root: Path, body: dict, ctx: dict) -> dict:
    audit_id = str(body.get("id") or "").strip()
    if not audit_id:
        raise ValueError("Provide audit entry 'id' to undo.")
    entries = read_audit(root, limit=200)
    target_entry = next((e for e in entries if e.get("id") == audit_id), None)
    if target_entry is None:
        raise ValueError(f"Audit entry '{audit_id}' not found.")
    if target_entry.get("reverted"):
        return {"ok": True, "message": "This change was already rolled back.", "already_reverted": True}

    rb = target_entry.get("rollback")
    if not isinstance(rb, dict) or not rb.get("type"):
        raise ValueError("This audit entry does not have an automatic rollback snapshot.")

    rb_type = rb["type"]
    if rb_type == "file_restore":
        rel = str(rb.get("path") or "")
        dest = (root / rel).resolve()
        if root.resolve() not in dest.parents and dest != root.resolve():
            raise ValueError("Invalid rollback target path.")
        content = rb.get("content")
        if content is None or content == "":
            if dest.exists():
                dest.unlink()
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(str(content), encoding="utf-8")
    elif rb_type == "env_restore":
        from core.console import control_plane_routes as cpr
        updates = rb.get("updates")
        if isinstance(updates, dict):
            cpr._write_env_updates(root / ".env", updates)
    else:
        raise ValueError(f"Unsupported rollback type '{rb_type}'.")

    record_audit(
        root,
        actor=ctx.get("by", "owner"),
        kind="undo",
        target=audit_id,
        summary=f"Rolled back '{target_entry.get('summary', audit_id)}'",
        before=target_entry.get("after"),
        after=target_entry.get("before"),
    )
    return {"ok": True, "undone_id": audit_id, "message": f"Reverted: {target_entry.get('summary', audit_id)}"}
