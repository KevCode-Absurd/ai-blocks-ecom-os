"""Unified multi-source sync & per-source freshness for the top bar and Data screen.

    GET  /api/desk/sync/status    live sync state + per-source dates (Meta, Store/Metabase, COGS, Today live)
    POST /api/desk/sync/all       trigger a full multi-source pull (Meta via Claude subscription + Metabase + COGS + DuckDB rebuild)
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from core.console import api, controls
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post


def _source_freshness(root: Path) -> dict:
    """Latest available dates across Meta, Store (Metabase/orders), COGS, and live-today snapshot."""
    root = Path(root)
    today_str = date.today().isoformat()
    meta_max = None
    orders_max = None
    cogs_skus = 0
    try:
        con = api._ro(root)  # noqa: SLF001
        try:
            r = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()
            if r and r[0]:
                meta_max = str(r[0])[:10]
            r2 = con.execute("SELECT max(order_date) FROM main.orders_enriched").fetchone()
            if r2 and r2[0]:
                orders_max = str(r2[0])[:10]
            r3 = con.execute("SELECT count(*) FROM main.sku_cogs_master").fetchone()
            if r3 and r3[0]:
                cogs_skus = int(r3[0])
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass

    # Check live-today snapshot (outputs/live/today.json)
    live_at = None
    live_date = None
    live_p = root / "outputs" / "live" / "today.json"
    if live_p.exists():
        try:
            lv = json.loads(live_p.read_text(encoding="utf-8"))
            live_at = lv.get("as_of") or lv.get("fetched_at") or lv.get("at")
            live_date = str(lv.get("date") or "")[:10] or None
        except (OSError, ValueError):
            pass

    # Check COGS export mtime & last_sync.json gold check
    cogs_at = None
    cogs_ok = True
    cogs_p = root / "inputs" / "sku_cogs.csv"
    if cogs_p.exists():
        cogs_at = datetime.fromtimestamp(cogs_p.stat().st_mtime).strftime("%Y-%m-%d")
    last_sync = {}
    ls_p = root / "outputs" / "sync" / "last_sync.json"
    if ls_p.exists():
        try:
            last_sync = json.loads(ls_p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    gold = (last_sync.get("checks") or {}).get("gold_check") or {}
    if gold:
        cogs_ok = all(bool(v.get("ok")) for v in gold.values() if isinstance(v, dict))

    yesterday = date.fromordinal(date.today().toordinal() - 1).isoformat()

    def _lag(d: str | None) -> int | None:
        if not d:
            return None
        try:
            return max(0, (date.today() - date.fromisoformat(d)).days)
        except ValueError:
            return None

    meta_lag = _lag(meta_max)
    orders_lag = _lag(orders_max)
    stale = bool((meta_lag is not None and meta_lag > 1) or (orders_lag is not None and orders_lag > 1))

    return {
        "today": today_str,
        "yesterday": yesterday,
        "stale": stale,
        "sources": {
            "meta": {
                "label": "Meta Ads",
                "latest": meta_max,
                "days_behind": meta_lag,
                "ok": meta_lag is not None and meta_lag <= 1,
                "today_live_at": live_at if live_date == today_str else None,
            },
            "store": {
                "label": "Store / Metabase",
                "latest": orders_max,
                "days_behind": orders_lag,
                "ok": orders_lag is not None and orders_lag <= 1,
            },
            "cogs": {
                "label": "COGS Sheet",
                "latest": cogs_at,
                "skus": cogs_skus,
                "ok": cogs_skus > 0,
                "metal_ok": cogs_ok,
            },
        },
        "last_sync_at": last_sync.get("finished"),
        "last_sync_mode": last_sync.get("mode"),
    }


def status(root: Path) -> dict:
    root = Path(root)
    base = controls.refresh_status(root)
    fresh = _source_freshness(root)
    return {**base, **fresh}


def trigger_all(root: Path, body: dict | None = None) -> dict:
    body = body or {}
    local = bool(body.get("local"))
    res = controls.refresh(Path(root), local=local)
    if body.get("include_today") and not local:
        try:
            from core.console import live_today  # noqa: PLC0415
            live_today.refresh(Path(root))
        except Exception:  # noqa: BLE001
            pass
    # Auto-create or weekly-refresh brand playbooks in background (non-blocking)
    try:
        import threading  # noqa: PLC0415
        from core.console import playbooks  # noqa: PLC0415
        threading.Thread(target=lambda: playbooks.refresh_if_due(Path(root)), daemon=True).start()
    except Exception:  # noqa: BLE001
        pass
    return {**res, **_source_freshness(Path(root))}


@route_get("desk/sync/status")
def _r_sync_status(root, q, ctx):
    return status(root)


_r_sync_status.nocache = True


@route_post("desk/sync/all", role="owner")
def _r_sync_all(root, body, ctx):
    return trigger_all(root, body)
