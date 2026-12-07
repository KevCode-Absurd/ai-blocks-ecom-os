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
    GET  desk/os/agency-matrix       Portfolio profit health, broken connectors & P0 actions across clients/
  Stage 28: Interactive Guided Onboarding Wizard
    POST desk/os/onboard             Zero-CLI brand setup (folder, .env, workspace.yaml, Brand Brain, first cycle)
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


def _breakeven_roas(root: Path) -> float:
    ws = root / "workspace.yaml"
    if ws.exists():
        try:
            d = yaml.safe_load(ws.read_text(encoding="utf-8")) or {}
            gm = d.get("gross_margin") or (d.get("economics") or {}).get("gross_margin")
            if gm and float(gm) > 0.05:
                return round(1.0 / float(gm), 2)
        except Exception:
            pass
    return 2.2


def _build_structure(root: Path, days: int = 30) -> dict:
    wh = root / "warehouse.duckdb"
    be_roas = _breakeven_roas(root)
    brand_name = root.name.replace("-", " ").replace("_", " ").title()
    ws = root / "workspace.yaml"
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

    con = read_scope.ro(wh)
    try:
        mx = con.execute("SELECT MAX(date) FROM meta_daily_insights").fetchone()
        max_day = mx[0] if mx and mx[0] else None
        if max_day is None:
            return {
                "brand": brand_name,
                "days": days,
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

    gm = 1.0 / be_roas if be_roas > 0 else 0.45

    def _health(roas: float, spend: float) -> str:
        if spend <= 0:
            return "off"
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
        ad_obj = {
            "id": str(aid),
            "name": str(aname or aid),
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
        adsets_by_camp.setdefault(str(cid or ""), []).append({
            "id": str(asid),
            "name": str(asname or asid),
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
        camp_obj = {
            "id": str(cid),
            "name": str(cname or cid),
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

    return {
        "brand": brand_name,
        "days": days,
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


@route_get("desk/os/structure")
def os_structure(root: Path, q: dict, ctx: dict) -> dict:
    try:
        days = max(7, min(365, int(q.get("days") or 30)))
    except ValueError:
        days = 30
    return _build_structure(root, days=days)


@route_post("desk/os/structure/action", role="owner", write=True)
def os_structure_action(root: Path, body: dict, ctx: dict) -> dict:
    entity_id = str(body.get("entity_id") or "").strip()
    entity_name = str(body.get("entity_name") or entity_id).strip()
    level = str(body.get("level") or "campaign").strip()
    action = str(body.get("action") or "pause").strip().lower()
    if not entity_id or action not in ("pause", "scale", "clone"):
        raise ValueError("Provide valid entity_id and action (pause|scale|clone).")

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
        summary=f"Queued {action} on {level} '{entity_name}' (safe approval gate)",
        before={"status": "active"},
        after={"status": "queued", "action": action},
    )
    return {"ok": True, "ticket": ticket, "message": f"Queued {action} for {entity_name} (dry-run safe)."}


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

@route_get("desk/os/agency-matrix")
def os_agency_matrix(root: Path, q: dict, ctx: dict) -> dict:
    # Brand wall: non-owner roles only see the active brand, never sibling client workspaces
    c = ctx or {}
    who = c.get("who") if isinstance(c.get("who"), dict) else {}
    role = c.get("role") or who.get("role")
    owner_scope = role is None or role == "owner"
    clients_dir = root.parent if root.parent.name == "clients" else (root / "clients")
    brands: list[dict] = []
    candidates = [child for child in sorted(clients_dir.iterdir())] if (owner_scope and clients_dir.is_dir()) else [root]
    for child in candidates:
        if not child.is_dir() or child.name.startswith(".") or child.name.startswith("_"):
            continue
        if not ((child / "workspace.yaml").exists() or (child / "warehouse.duckdb").exists()):
            continue
        b_name = child.name.replace("-", " ").replace("_", " ").title()
        currency = "INR"
        ws = child / "workspace.yaml"
        if ws.exists():
            try:
                w = yaml.safe_load(ws.read_text(encoding="utf-8")) or {}
                b_name = str(w.get("name") or w.get("brand_name") or b_name)
                currency = str(w.get("currency") or currency)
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
                    mx = con.execute("SELECT MAX(date) FROM meta_daily_insights").fetchone()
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
        pending_p0 = 0
        try:
            from core.console import control_plane_routes as cpr
            h = cpr.scan_health(child)
            broken = int(h.get("broken_count") or 0)
        except Exception:
            pass
        loop_file = child / "outputs" / "agents_os" / "daily_loop.json"
        if loop_file.exists():
            try:
                ld = json.loads(loop_file.read_text(encoding="utf-8"))
                actions_list = ld.get("prioritized_actions") or ld.get("today_actions") or []
                pending_p0 = sum(1 for a in actions_list if a.get("status") in (None, "pending", "proposed"))
            except (OSError, ValueError):
                pass

        mer = round(rev_30d / spend_30d, 2) if spend_30d > 0 else 0.0
        status = "broken" if broken > 0 else ("ok" if spend_30d > 0 else "warn")
        brands.append({
            "id": child.name,
            "name": b_name,
            "currency": currency,
            "active": child.resolve() == root.resolve(),
            "spend_30d": round(spend_30d, 2),
            "revenue_30d": round(rev_30d, 2),
            "roas_30d": mer,
            "last_synced": last_day,
            "broken_count": broken,
            "pending_actions": pending_p0,
            "status": status,
        })

    return {
        "active_brand": root.name,
        "brand_count": len(brands),
        "total_spend_30d": round(sum(b["spend_30d"] for b in brands), 2),
        "total_revenue_30d": round(sum(b["revenue_30d"] for b in brands), 2),
        "total_broken": sum(b["broken_count"] for b in brands),
        "brands": brands,
    }


# ---------- Stage 28: Interactive Guided Onboarding Wizard ----------

@route_post("desk/os/onboard", role="owner", write=True)
def os_onboard(root: Path, body: dict, ctx: dict) -> dict:
    raw_slug = str(body.get("slug") or body.get("brand_id") or "").strip().lower()
    brand_name = str(body.get("name") or "").strip()
    if not raw_slug and brand_name:
        raw_slug = re.sub(r"[^a-z0-9]+", "-", brand_name.lower()).strip("-")[:32]
    if not SAFE_SLUG_RE.match(raw_slug):
        raise ValueError("Brand slug must be lowercase letters/digits/hyphens (2–36 chars).")
    if not brand_name:
        brand_name = raw_slug.replace("-", " ").title()

    clients_dir = root.parent if root.parent.name == "clients" else (root / "clients")
    target = (clients_dir / raw_slug).resolve()
    if clients_dir.resolve() not in target.parents:
        raise ValueError("Invalid brand directory path.")

    (target / "config").mkdir(parents=True, exist_ok=True)
    (target / "brand_brain").mkdir(parents=True, exist_ok=True)
    (target / "outputs" / "console").mkdir(parents=True, exist_ok=True)

    currency = str(body.get("currency") or "INR").strip().upper()[:3]
    store_url = str(body.get("store_url") or "").strip()
    gross_margin = float(body.get("gross_margin") or 0.55)
    ws_data = {
        "name": brand_name,
        "slug": raw_slug,
        "currency": currency,
        "store_url": store_url,
        "gross_margin": round(max(0.1, min(0.95, gross_margin)), 3),
        "created_at": _now_iso(),
    }
    (target / "workspace.yaml").write_text(yaml.safe_dump(ws_data, sort_keys=False), encoding="utf-8")

    # Save optional provided API keys into new brand's .env
    env_keys = body.get("env") if isinstance(body.get("env"), dict) else {}
    saved_keys: list[str] = []
    if env_keys:
        from core.console import control_plane_routes as cpr
        clean_updates = {str(k).strip().upper(): str(v).strip() for k, v in env_keys.items() if str(v).strip()}
        if clean_updates:
            saved_keys = cpr._write_env_updates(target / ".env", clean_updates)

    # Seed Brand Brain starter
    bb_file = target / "brand_brain" / "01_brand_identity.md"
    if not bb_file.exists():
        bb_file.write_text(
            f"# {brand_name} — Brand Identity\n\n- Store URL: {store_url or 'TBD'}\n- Currency: {currency}\n- Target Gross Margin: {int(gross_margin * 100)}%\n",
            encoding="utf-8",
        )

    # Seed default Agent OS config & initial cycle
    from core.orchestrator import agent_os
    agent_os.run_orchestrator_cycle(target)

    record_audit(
        root,
        actor=ctx.get("by", "owner"),
        kind="brand_onboard",
        target=raw_slug,
        summary=f"Onboarded new brand '{brand_name}' ({raw_slug}) via UI wizard",
        after={"slug": raw_slug, "currency": currency, "keys_saved": len(saved_keys)},
    )
    return {
        "ok": True,
        "brand_id": raw_slug,
        "name": brand_name,
        "saved_keys": saved_keys,
        "steps_completed": [
            "Workspace & economics initialized",
            f"Saved {len(saved_keys)} API credentials privately to .env",
            "Seeded canonical Brand Brain identity doc",
            "Bootstrapped Specialist -> Orchestrator -> Comms daily loop",
        ],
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
