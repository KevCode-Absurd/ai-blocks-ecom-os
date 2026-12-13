"""Unified multi-source sync & per-source freshness for the top bar and Data screen.

    GET  /api/desk/sync/status    live sync state + per-source dates (Meta, Store/Metabase, COGS, Today live)
                                  + "intraday": when today's numbers are from, stale or not, the next automatic refresh
    POST /api/desk/sync/live      refresh today's numbers now (read-only)
    POST /api/desk/sync/all       trigger a full multi-source pull (Meta via Claude subscription + Metabase + COGS + DuckDB rebuild)
"""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from core.console import api, controls
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

# Daily close (local time), when the always-on worker is not doing it: from 00:30 (core/alwayson/autosync.FINAL_AFTER)
# one quick pull of yesterday and today (the one engine, core/alwayson/autosync.py) runs until yesterday is final:
# Meta and the store have it and every cross-screen check passes (autosync.settle). No T-8 re-pull: the weekly
# re-check of the last 7 days is the worker's Monday nightly (notifications.yaml refresh.recheck_week).
MIDNIGHT_RECONCILE_HM = (0, 30)
RETRY_COOLDOWN_SEC = 1800
FATAL_RETRY_COOLDOWN_SEC = 14400  # 4h backoff when Claude OAuth expired or weekly limit hit (prevents retry storms)
_FATAL_RECONCILE_ERR_RE = __import__("re").compile(
    r"weekly limit|usage limit|limit .{0,20}resets|credit balance|failed to authenticate|"
    r"oauth session expired|session expired|not logged in|unauthorized|claude_not_found",
    __import__("re").I,
)
_RECONCILE_LOCK = threading.Lock()
_RECONCILE_RUNNING = False
_BRAND_RECONCILE_ACTIVE: set[str] = set()


def _is_demo_brand(root: Path) -> bool:
    """True when workspace.yaml or brand.yaml marks this brand as a demo/sandbox fixture."""
    import yaml
    root = Path(root)
    for fname in ("workspace.yaml", "brand.yaml"):
        p = root / fname
        if p.is_file():
            try:
                data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                if isinstance(data, dict) and data.get("demo") is True:
                    return True
            except Exception:
                pass
    return False

# Intraday: between those two daily pulls, today's numbers (core/console/live_today.py: read-only Meta GETs plus the
# store's orders so far) refresh on a timer while the console runs, so no screen sits up to a day behind. The brand
# knob sync.intraday_refresh_min sets how often (pack default 120 minutes, 0 = off). Only the active brand refreshes;
# another brand refreshes when it is opened. Today's numbers older than the interval plus a grace are marked stale.
INTRADAY_DEFAULT_MIN = 120
INTRADAY_STALE_GRACE_MIN = 15
_INTRADAY_LAST_TRY: dict[str, datetime] = {}
_INTRADAY_LOCK = threading.Lock()


_FRESHNESS_LOCK = threading.Lock()
_FRESHNESS_CACHE: dict[str, tuple[tuple[int, int], tuple[str | None, str | None, int]]] = {}


def _source_freshness(root: Path, *, live_data: dict | None = None) -> dict:
    """Latest available dates across Meta, Store (Metabase/orders), COGS, and live-today snapshot."""
    root = Path(root)
    today_str = date.today().isoformat()
    meta_max = None
    orders_max = None
    cogs_skus = 0
    db_path = root / "warehouse.duckdb"
    db_key: tuple[int, int] | None = None
    if db_path.is_file():
        try:
            st = db_path.stat()
            db_key = (st.st_mtime_ns, st.st_size)
        except OSError:
            db_key = None
    rkey = str(root.resolve())
    cached_vals = None
    if db_key is not None:
        with _FRESHNESS_LOCK:
            hit = _FRESHNESS_CACHE.get(rkey)
            if hit is not None and hit[0] == db_key:
                cached_vals = hit[1]
    if cached_vals is not None:
        meta_max, orders_max, cogs_skus = cached_vals
    elif db_key is not None:
        try:
            con = api._ro(root)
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
            with _FRESHNESS_LOCK:
                _FRESHNESS_CACHE[rkey] = (db_key, (meta_max, orders_max, cogs_skus))
        except Exception:
            pass

    # Today so far: the warehouse's live_today table (outputs/live/today.json only for a brand not moved yet)
    live_at = None
    live_date = None
    live_age_sec = None
    live_has_campaigns = False
    if live_data is not None:
        lv = live_data
    else:
        try:
            from core.console import live_today
            lv = live_today.today_data(root) or {}
        except Exception:
            lv = {}
    if lv:
        live_at = lv.get("as_of") or lv.get("fetched_at") or lv.get("at")
        live_date = str(lv.get("date") or "")[:10] or None
        live_has_campaigns = isinstance(lv.get("campaigns"), list)
        try:
            live_age_sec = max(0, int((datetime.now() - datetime.fromisoformat(str(live_at)[:19])).total_seconds()))
        except (TypeError, ValueError):
            live_age_sec = None

    # Check live Meta status snapshot (outputs/console/live_status.json)
    status_at = None
    status_age_sec = None
    status_campaigns = 0
    status_p = root / "outputs" / "console" / "live_status.json"
    if status_p.exists():
        try:
            ls_data = json.loads(status_p.read_text(encoding="utf-8"))
            if isinstance(ls_data, dict):
                status_at = ls_data.get("as_of")
                status_campaigns = len(ls_data.get("campaigns") or [])
                status_age_sec = max(0, int(datetime.now().timestamp() - status_p.stat().st_mtime))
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
        "live_status_as_of": status_at,
        "live_status_age_sec": status_age_sec,
        "live_campaigns_count": status_campaigns,
        "today_live_fresh": bool(live_date == today_str),
        "today_live_age_sec": live_age_sec if live_date == today_str else None,
        "today_live_has_campaigns": bool(live_date == today_str and live_has_campaigns),
        "sources": {
            "meta": {
                "label": "Meta Ads",
                "latest": meta_max,
                "days_behind": meta_lag,
                "ok": meta_lag is not None and meta_lag <= 1,
                "today_live_at": live_at if live_date == today_str else None,
                "live_status_at": status_at,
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


def _reconcile_state_path(root: Path) -> Path:
    return Path(root) / "outputs" / "sync" / "reconcile_state.json"


def _load_reconcile_state(root: Path) -> dict:
    p = _reconcile_state_path(root)
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_reconcile_state(root: Path, st: dict) -> None:
    p = _reconcile_state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(st, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(p)


def reconcile_needed(root: Path, *, now: datetime | None = None, fresh: dict | None = None) -> tuple[bool, str]:
    """Return (due, phase) for a brand's automatic daily T-1 reconciliation.

    Demo/sandbox brands never trigger background reconciles.
    Phases (from 00:30):
      - 'missing_yesterday': Meta or Store daily tables don't yet have yesterday (T-1)
      - 'not_final':         they have it, but no pull of it after 00:30 settled it yet (core/alwayson/autosync)
    """
    if _is_demo_brand(root):
        return False, ""
    now_dt = now or datetime.now()
    if (now_dt.hour, now_dt.minute) < MIDNIGHT_RECONCILE_HM:
        return False, ""
    yesterday = (now_dt.date() - timedelta(days=1)).isoformat()
    fresh = fresh if fresh is not None else _source_freshness(root)
    meta_latest = (fresh.get("sources") or {}).get("meta", {}).get("latest")
    store_latest = (fresh.get("sources") or {}).get("store", {}).get("latest")
    st = _load_reconcile_state(root)

    # Cooldown after any recent attempt so an outage, auth expiry, or single lagging source (e.g. store behind Meta)
    # never triggers a 1-minute retry storm that burns Claude tokens.
    last_attempt = st.get("last_attempt_at")
    if last_attempt:
        try:
            age = (now_dt - datetime.fromisoformat(str(last_attempt)[:19])).total_seconds()
            last_err = str(st.get("last_error") or "")
            cooldown = FATAL_RETRY_COOLDOWN_SEC if (last_err and _FATAL_RECONCILE_ERR_RE.search(last_err)) else RETRY_COOLDOWN_SEC
            if 0 <= age < cooldown:
                return False, ""
        except ValueError:
            pass

    if (meta_latest and meta_latest < yesterday) or (store_latest and store_latest < yesterday):
        return True, "missing_yesterday"

    from core.alwayson import autosync
    if autosync.running(root):
        return False, ""
    if not autosync.yesterday_final(root, now_dt.date()):
        last_ok = st.get("last_ok_at")
        if last_ok and st.get("last_reconciled_for") == yesterday and str(last_ok)[:10] == now_dt.date().isoformat():
            return False, ""          # pulled and checked after 00:30; what is left is for the owner (the brief says why)
        return True, "not_final"
    return False, ""


def _discover_brands(active_root: Path) -> list[Path]:
    """Active brand first (if non-demo), then non-demo sibling brands under clients/ with workspace.yaml + warehouse.duckdb."""
    active_root = Path(active_root).resolve()
    out = [] if _is_demo_brand(active_root) else [active_root]
    parent = active_root.parent
    if parent.is_dir():
        for d in sorted(parent.iterdir()):
            if (
                d.is_dir()
                and d.resolve() != active_root
                and (d / "workspace.yaml").is_file()
                and (d / "warehouse.duckdb").is_file()
                and not _is_demo_brand(d)
            ):
                out.append(d.resolve())
    return out


def reconcile_brand(root: Path, *, force: bool = False, include_today: bool = True, wait: bool = False, now: datetime | None = None) -> dict:
    """Priority-tiered T-1 + today reconcile: runs Tier-1 fast yesterday+today numeric delta first so KPIs update in
    seconds, then schedules Tier-2 secondary enrichments asynchronously in the background. Single-flight per brand."""
    root = Path(root).resolve()
    if _is_demo_brand(root) and not force:
        return {**status(root), "started": False, "skipped": True, "reason": "demo_brand"}
    now_dt = now or datetime.now()
    yesterday = (now_dt.date() - timedelta(days=1)).isoformat()
    due, phase = reconcile_needed(root, now=now_dt)
    if not force and not due:
        return {**status(root), "started": False, "skipped": True, "reason": "up_to_date"}

    bk = str(root)
    with _RECONCILE_LOCK:
        if bk in _BRAND_RECONCILE_ACTIVE:
            return {**status(root), "started": False, "skipped": True, "reason": "already_running"}
        _BRAND_RECONCILE_ACTIVE.add(bk)

    def _run():
        try:
            st = _load_reconcile_state(root)
            st["last_attempt_at"] = datetime.now().isoformat(timespec="seconds")
            st["last_phase"] = "manual" if force else phase
            _save_reconcile_state(root, st)
            from core.alwayson import autosync
            from core.connect import connections
            # Tier 1: fast yesterday + today numeric delta (seconds, non-blocking for secondary work)
            res = autosync.run(root, "quick", force_yesterday=True)
            ok_run = autosync.ok(res)
            fresh_after = _source_freshness(root)
            meta_after = (fresh_after.get("sources") or {}).get("meta", {}).get("latest") or ""
            store_after = (fresh_after.get("sources") or {}).get("store", {}).get("latest") or ""
            pull_err = str((res.get("pull") or {}).get("error") or (res.get("meta_store") or {}).get("message") or "")
            both_fresh = (meta_after >= yesterday) and (not store_after or store_after >= yesterday)
            st["last_status"] = "ok" if (ok_run and both_fresh) else ("partial" if ok_run else "failed")
            st["meta_latest"] = meta_after
            st["store_latest"] = store_after
            st["last_error"] = "" if st["last_status"] == "ok" else pull_err[:240]
            if st["last_status"] == "ok":
                st["last_ok_at"] = datetime.now().isoformat(timespec="seconds")
                st["last_reconciled_for"] = yesterday
            st["settled"] = (res.get("settle") or {}).get("settled")
            _save_reconcile_state(root, st)
            # Tier 2: schedule secondary nightly enrichments asynchronously after Tier-1 KPIs are live
            if ok_run:
                acct = str((connections.load(root).get("meta") or {}).get("account_id") or "")
                autosync.schedule_tier2(root, acct=acct, include_creatives=True, include_nightly=True)
        finally:
            with _RECONCILE_LOCK:
                _BRAND_RECONCILE_ACTIVE.discard(bk)

    if wait:
        _run()
        return {**status(root), "started": True, "skipped": False}

    threading.Thread(target=_run, name=f"reconcile-{root.name}", daemon=True).start()
    return {**status(root), "started": True, "skipped": False, "phase": "manual" if force else phase}


def reconcile_due_brands(active_root: Path, *, now: datetime | None = None) -> list[str]:
    """Check all configured brands and reconcile any that are due (00:05 close / 06:15 settle) in a background thread."""
    global _RECONCILE_RUNNING
    now_dt = now or datetime.now()
    brands = _discover_brands(active_root)
    due_list: list[tuple[Path, str]] = []
    for b in brands:
        due, phase = reconcile_needed(b, now=now_dt)
        if due:
            due_list.append((b, phase))
    if not due_list:
        return []
    with _RECONCILE_LOCK:
        if _RECONCILE_RUNNING or controls.REFRESH.get("state") == "running":
            return []
        _RECONCILE_RUNNING = True

    def _worker():
        global _RECONCILE_RUNNING
        try:
            for b, _ph in due_list:
                reconcile_brand(b, force=True, include_today=True, wait=True)
        finally:
            with _RECONCILE_LOCK:
                _RECONCILE_RUNNING = False

    threading.Thread(target=_worker, name="daily-reconcile-all-brands", daemon=True).start()
    return [b.name for b, _ in due_list]


def intraday_every_min(root: Path) -> int:
    """Minutes between automatic refreshes of today's numbers for this brand (0 = off)."""
    try:
        from core.engine.tuning import Tuning
        return max(0, int(Tuning(Path(root)).get("sync.intraday_refresh_min", INTRADAY_DEFAULT_MIN)))
    except Exception:
        return INTRADAY_DEFAULT_MIN


def _today_as_of(root: Path, now_dt: datetime, *, live_data: dict | None = None) -> datetime | None:
    """When today's numbers in the warehouse (live_today) were taken, or None when there are none for today."""
    if live_data is not None:
        lv = live_data
    else:
        try:
            from core.console import live_today
            lv = live_today.today_data(Path(root))
        except Exception:
            return None
    if not isinstance(lv, dict) or str(lv.get("date") or "")[:10] != now_dt.date().isoformat():
        return None
    raw = str(lv.get("as_of") or "")[:19]
    try:
        return datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def intraday_needed(root: Path, *, now: datetime | None = None) -> tuple[bool, str]:
    """(due, reason) for the automatic refresh of today's numbers.

    Due when the interval is on and today's snapshot is missing or at least one interval old, and the last automatic
    try was at least one interval ago (so a failing source is not asked again every minute). Never while a live
    refresh, a full sync or a daily reconcile is already running."""
    root = Path(root)
    now_dt = now or datetime.now()
    every = intraday_every_min(root)
    if every <= 0:
        return False, "off"
    if _RECONCILE_RUNNING or controls.REFRESH.get("state") == "running":
        return False, "busy"
    from core.console import live_today
    if live_today.brand_state(root).get("state") == "running":
        return False, "busy"
    from core.alwayson import autosync
    if autosync.running(root):
        return False, "busy"
    step = timedelta(minutes=every)
    with _INTRADAY_LOCK:
        last_try = _INTRADAY_LAST_TRY.get(str(root.resolve()))
    if last_try is not None and timedelta(0) <= now_dt - last_try < step:
        return False, "tried_recently"
    as_of = _today_as_of(root, now_dt)
    if as_of is None:
        return True, "no_today_yet"
    if now_dt - as_of >= step:
        return True, "old"
    return False, "fresh"


def refresh_intraday_if_due(root: Path, *, now: datetime | None = None, refresher=None, has_claude=None) -> dict:
    """Start one read-only refresh of today's numbers (live_today.refresh) when it is due. Returns what happened.

    Skips quietly when no read-only Meta route exists for the brand (no token and no Claude). Under the test suite
    (ECOMOS_AI_OFF set) the real refresh never starts from the timer: a test passes its own `refresher`."""
    import os
    from core.console import live_today
    root = Path(root)
    if refresher is None and os.environ.get("ECOMOS_AI_OFF"):
        return {"started": False, "reason": "ai_off"}
    now_dt = now or datetime.now()
    due, why = intraday_needed(root, now=now_dt)
    if not due:
        return {"started": False, "reason": why}
    with _INTRADAY_LOCK:
        _INTRADAY_LAST_TRY[str(root.resolve())] = now_dt
    if has_claude is None:
        def has_claude() -> bool:
            from core.act import mcp_runner
            return bool(mcp_runner.can_run(root))
    try:
        how = live_today.meta_route(root, has_claude)
    except Exception:
        return {"started": False, "reason": "no_route"}
    if not how.get("route"):
        return {"started": False, "reason": "no_route"}
    (refresher or live_today.refresh)(root, include_live_status=True)
    return {"started": True, "reason": why}


def _intraday_info(root: Path, now: datetime | None = None, *, live_data: dict | None = None) -> dict:
    """What the top bar shows about today's numbers: when they are from, whether they are stale, the next refresh."""
    now_dt = now or datetime.now()
    every = intraday_every_min(root)
    as_of = _today_as_of(root, now_dt, live_data=live_data)
    limit = timedelta(minutes=(every or INTRADAY_DEFAULT_MIN) + INTRADAY_STALE_GRACE_MIN)
    age_min = int((now_dt - as_of).total_seconds() // 60) if as_of else None
    next_at = None
    if every and as_of:
        next_at = max(as_of + timedelta(minutes=every), now_dt).isoformat(timespec="minutes")
    return {
        "on": every > 0,
        "every_min": every,
        "today_as_of": as_of.isoformat(timespec="minutes") if as_of else None,
        "age_min": age_min,
        "stale": as_of is None or (now_dt - as_of) > limit,
        "next_at": next_at,
    }


def status(root: Path) -> dict:
    root = Path(root)
    base = controls.refresh_status(root)
    from core.alwayson import autosync
    from core.console import live_today
    try:
        lv = live_today.today_data(root) or {}
    except Exception:
        lv = {}
    fresh = _source_freshness(root, live_data=lv)
    live_state = live_today.brand_state(root)
    rec = _load_reconcile_state(root)
    due, phase = reconcile_needed(root, fresh=fresh)
    return {
        **base,
        **fresh,
        "live_refresh": live_state,
        "tier2": autosync.tier2_status(root),
        "intraday": _intraday_info(root, live_data=lv),
        "reconcile": {
            "schedule": "from 00:30 until yesterday is final",
            "needs_reconcile": due,
            "phase": phase,
            "last_reconciled_for": rec.get("last_reconciled_for"),
            "last_ok_at": rec.get("last_ok_at"),
            "last_status": rec.get("last_status"),
        },
    }


PAGE_SCOPES = ("overview", "meta", "stock", "google", "full")


def trigger_live(root: Path, body: dict | None = None) -> dict:
    """Fast page-priority live sync: refreshes the active screen's Tier-1 metrics first.

    Scopes:
      - ``overview`` (Homepage): Tier-1 numeric KPIs only (account spend/revenue + store orders) for fastest paint;
        skips heavy live campaign/adset tree until the user opens an Ads screen.
      - ``meta`` (Meta Ads / Manager): Tier-1 numbers + live campaign/adset/ad active status.
      - ``stock`` (Founder / Inventory): Tier-1 numbers + background read-only stock pull when configured.
      - ``google`` (Google Ads / GA4): Tier-1 numbers.
    Skips if already fresh within max_age_sec unless force=True."""
    from core.console import live_today
    root = Path(root)
    body = body or {}
    scope = str(body.get("scope") or "meta").strip().lower()
    if scope not in PAGE_SCOPES:
        scope = "meta"
    if scope == "full":
        return trigger_all(root, body)

    include_status = scope != "overview"
    force = bool(body.get("force", True))
    max_age = int(body.get("max_age_sec") or 300)
    fresh = _source_freshness(root)
    status_fresh = (
        True
        if not include_status
        else (fresh.get("live_status_age_sec") is not None and fresh["live_status_age_sec"] <= max_age)
    )
    already_fresh = (
        not force
        and fresh.get("today_live_fresh")
        and (scope == "overview" or fresh.get("today_live_has_campaigns"))
        and fresh.get("today_live_age_sec") is not None
        and fresh["today_live_age_sec"] <= max_age
        and status_fresh
    )
    if already_fresh:
        return {**status(root), "started": False, "skipped": True, "reason": "already_fresh", "scope": scope}
    snap = live_today.refresh(root, include_live_status=include_status)
    if scope == "stock":
        try:
            from core.engine import stock as stock_mod
            threading.Thread(target=lambda: stock_mod.pull(root), name=f"stock-refresh-{root.name}", daemon=True).start()
        except Exception:
            pass
    return {
        **status(root),
        "started": snap.get("state") == "running",
        "skipped": False,
        "scope": scope,
        "priority": "tier1_kpis" if scope == "overview" else "page_live",
        "live": snap,
    }


def trigger_all(root: Path, body: dict | None = None) -> dict:
    body = body or {}
    local = bool(body.get("local"))
    res = controls.refresh(Path(root), local=local)       # today is part of the same pull (core/alwayson/autosync)
    # Auto-create or weekly-refresh brand playbooks in background (non-blocking)
    try:
        import threading
        from core.console import playbooks
        threading.Thread(target=lambda: playbooks.refresh_if_due(Path(root)), daemon=True).start()
    except Exception:
        pass
    return {**res, **_source_freshness(Path(root))}


@route_get("desk/sync/status")
def _r_sync_status(root, q, ctx):
    return status(root)


_r_sync_status.nocache = True


@route_post("desk/sync/live", role="editor")
def _r_sync_live(root, body, ctx):
    return trigger_live(root, body)


@route_post("desk/sync/all", role="owner")
def _r_sync_all(root, body, ctx):
    return trigger_all(root, body)


@route_post("desk/sync/reconcile", role="editor")
def _r_sync_reconcile(root, body, ctx):
    body = body or {}
    return reconcile_brand(root, force=bool(body.get("force", True)), include_today=bool(body.get("include_today", True)), wait=False)
