"""Persistent scheduled actions store, executor, and background daemon for Copilot.

Jobs are stored atomically per brand at `<root>/outputs/console/scheduled_actions.json`.
Meta mutations (`pause`, `restart`, `budget`) always execute through `core.console.controls.create`
so dry-run guards, permission modes, decision-ledger logging, and Claude Meta MCP execution stay unified.
"""

from __future__ import annotations

import json
import math
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from core.console import controls, live_today

ACTION_ALIASES = {
    "pause": "pause",
    "restart": "restart",
    "turn_on": "restart",
    "enable": "restart",
    "unpause": "restart",
    "budget": "budget",
    "reminder": "reminder",
}
META_ACTIONS = ("pause", "restart", "budget")
LEVEL_ALIASES = {
    "campaign": "campaign",
    "adset": "adset",
    "ad_set": "adset",
    "ad": "ad",
}
ACTIVE_STATUSES = ("running", "scheduled")

_LOCK = threading.RLock()
_DAEMON_LOCK = threading.Lock()
_DAEMON_THREAD: threading.Thread | None = None
_DAEMON_ROOT_FN: Callable[[], Path | str | None] | None = None
_DAEMON_STATE: dict = {
    "running": False,
    "interval_sec": 15,
    "last_tick_at": None,
    "ticks": 0,
    "last_error": None,
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _store_path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / "scheduled_actions.json"


def _reminders_path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / "reminders.jsonl"


def _parse_run_at(raw: object) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("run_at is required (ISO datetime, e.g. YYYY-MM-DDTHH:MM)")
    s = raw.strip()
    if "T" not in s and "t" not in s and " " not in s:
        raise ValueError("run_at must include date and time (YYYY-MM-DDTHH:MM or YYYY-MM-DDTHH:MM:SS)")
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as e:
        raise ValueError(f"invalid run_at datetime {raw!r}: expected YYYY-MM-DDTHH:MM or YYYY-MM-DDTHH:MM:SS") from e
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _normalize_run_at(raw: object) -> str:
    return _parse_run_at(raw).isoformat(timespec="seconds")


def _normalize_action(raw: object) -> str:
    key = str(raw or "").strip().lower()
    action = ACTION_ALIASES.get(key)
    if not action:
        raise ValueError(f"unsupported action {raw!r}; expected pause, restart, budget, or reminder")
    return action


def _normalize_level(raw: object) -> str:
    if raw is None or not str(raw).strip():
        return "campaign"
    key = str(raw).strip().lower()
    level = LEVEL_ALIASES.get(key)
    if not level:
        raise ValueError(f"invalid level {raw!r}; expected campaign, adset, or ad")
    return level


def _parse_positive_budget(raw: object) -> float:
    if raw is None or isinstance(raw, bool):
        raise ValueError("budget action requires a positive numeric value")
    try:
        val = float(str(raw).replace(",", "").strip())
    except (TypeError, ValueError):
        raise ValueError("budget action requires a positive numeric value") from None
    if not math.isfinite(val) or val <= 0:
        raise ValueError("budget action requires a positive numeric value")
    return round(val, 2)


def _default_title(action: str, entity_name: str, entity_id: str | None, value: float | None, note: str, why: str) -> str:
    target = entity_name or (str(entity_id) if entity_id else "item")
    if action == "pause":
        return f"Pause {target}"
    if action == "restart":
        return f"Turn on {target}"
    if action == "budget":
        val_str = f"{value:,.2f}".rstrip("0").rstrip(".") if value is not None else ""
        return f"Set daily budget to {val_str} on {target}"
    return (note or why or "Scheduled reminder")[:120]


def _load_jobs(root: Path) -> list[dict]:
    p = _store_path(root)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, list):
        return [j for j in data if isinstance(j, dict)]
    if isinstance(data, dict) and isinstance(data.get("jobs"), list):
        return [j for j in data["jobs"] if isinstance(j, dict)]
    return []


def _save_jobs(root: Path, jobs: list[dict]) -> None:
    p = _store_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(jobs, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(p)


def _brand_mode(root: Path) -> str:
    try:
        cfg = controls.config(root)
        return "dry_run" if cfg.get("dry_run") else "live"
    except Exception:
        return "dry_run"


def list_jobs(root: Path) -> list[dict]:
    """Return all scheduled actions: running/scheduled first (run_at asc), then finished (executed_at/updated_at desc)."""
    with _LOCK:
        jobs = [dict(j) for j in _load_jobs(Path(root))]
    active = [j for j in jobs if j.get("status") in ACTIVE_STATUSES]
    finished = [j for j in jobs if j.get("status") not in ACTIVE_STATUSES]
    active.sort(key=lambda j: (0 if j.get("status") == "running" else 1, str(j.get("run_at") or ""), str(j.get("created_at") or "")))
    finished.sort(
        key=lambda j: (str(j.get("executed_at") or j.get("updated_at") or j.get("created_at") or ""), str(j.get("updated_at") or "")),
        reverse=True,
    )
    return active + finished


def add_job(root: Path, spec: dict, *, by: str = "owner") -> dict:
    """Validate and persist a new scheduled action for the brand."""
    if not isinstance(spec, dict):
        raise ValueError("job spec must be an object")
    root = Path(root)
    action = _normalize_action(spec.get("action"))
    level = _normalize_level(spec.get("level"))
    run_at_iso = _normalize_run_at(spec.get("run_at"))

    entity_id_raw = spec.get("entity_id")
    entity_id = str(entity_id_raw).strip() if entity_id_raw is not None and str(entity_id_raw).strip() else None
    entity_name = str(spec.get("entity_name") or "").strip()
    why = str(spec.get("why") or "").strip()[:300]
    note = str(spec.get("note") or "").strip()[:1000]

    value = None
    if action in META_ACTIONS:
        if not entity_id:
            raise ValueError(f"entity_id is required for {action} actions")
        if action == "budget":
            value = _parse_positive_budget(spec.get("value"))
    else:
        value = spec.get("value")

    title = str(spec.get("title") or "").strip()[:160] or _default_title(action, entity_name, entity_id, value, note, why)
    now_iso = _now_iso()
    job = {
        "id": f"SA-{datetime.now().strftime('%m%d')}-{secrets.token_hex(3)}",
        "title": title,
        "action": action,
        "level": level,
        "entity_id": entity_id,
        "entity_name": entity_name,
        "value": value,
        "why": why,
        "note": note,
        "refresh_meta": bool(spec.get("refresh_meta", False)),
        "run_at": run_at_iso,
        "created_at": now_iso,
        "updated_at": now_iso,
        "created_by": by,
        "thread_id": spec.get("thread_id") or None,
        "status": "scheduled",
        "mode": _brand_mode(root),
        "ticket_id": None,
        "result": None,
        "error": None,
        "executed_at": None,
    }
    with _LOCK:
        jobs = _load_jobs(root)
        jobs.append(job)
        _save_jobs(root, jobs)
    return dict(job)


def cancel_job(root: Path, job_id: str) -> dict:
    """Mark a scheduled action as cancelled."""
    root = Path(root)
    with _LOCK:
        jobs = _load_jobs(root)
        target = next((j for j in jobs if j.get("id") == job_id), None)
        if target is None:
            raise ValueError(f"scheduled action not found: {job_id}")
        target["status"] = "cancelled"
        target["updated_at"] = _now_iso()
        _save_jobs(root, jobs)
        return dict(target)


def delete_job(root: Path, job_id: str) -> bool:
    """Remove a scheduled action from the store."""
    root = Path(root)
    with _LOCK:
        jobs = _load_jobs(root)
        kept = [j for j in jobs if j.get("id") != job_id]
        if len(kept) == len(jobs):
            return False
        _save_jobs(root, kept)
        return True


def reschedule_job(root: Path, job_id: str, run_at: str) -> dict:
    """Update a job's run_at time, reset its status to scheduled, and clear any previous error."""
    root = Path(root)
    run_at_iso = _normalize_run_at(run_at)
    with _LOCK:
        jobs = _load_jobs(root)
        target = next((j for j in jobs if j.get("id") == job_id), None)
        if target is None:
            raise ValueError(f"scheduled action not found: {job_id}")
        target["run_at"] = run_at_iso
        target["status"] = "scheduled"
        target["error"] = None
        target["updated_at"] = _now_iso()
        _save_jobs(root, jobs)
        return dict(target)


def execute_job(root: Path, job_id: str, *, by: str = "owner", executor=None) -> dict:
    """Execute one scheduled action immediately and persist its outcome."""
    root = Path(root)
    with _LOCK:
        jobs = _load_jobs(root)
        target = next((j for j in jobs if j.get("id") == job_id), None)
        if target is None:
            raise ValueError(f"scheduled action not found: {job_id}")
        target["status"] = "running"
        target["updated_at"] = _now_iso()
        _save_jobs(root, jobs)
        job = dict(target)

    updates: dict
    try:
        action = job.get("action")
        if action in META_ACTIONS:
            body = {
                "level": job["level"],
                "entity_id": job["entity_id"],
                "action": action,
                **({"value": job["value"]} if action == "budget" else {}),
                "why": job.get("why") or f"Scheduled Atlas AI action ({job['id']})",
            }
            t = controls.create(root, body, by=by, executor=executor)
            now_iso = _now_iso()
            status = "failed" if t.get("status") == "failed" else "executed"
            updates = {
                "ticket_id": t.get("ticket_id"),
                "mode": "dry_run" if t.get("dry_run") else "live",
                "result": t.get("result") or f"{t.get('status')}: {t.get('ticket_id')}",
                "status": status,
                "error": t.get("result") if status == "failed" else None,
                "executed_at": now_iso,
                "updated_at": now_iso,
            }
        elif action == "reminder":
            if job.get("refresh_meta"):
                try:
                    live_today.refresh(root)
                except Exception:
                    pass
            now_iso = _now_iso()
            rem = {
                "at": now_iso,
                "job_id": job["id"],
                "title": job.get("title"),
                "note": job.get("note"),
                "why": job.get("why"),
                "entity_id": job.get("entity_id"),
                "entity_name": job.get("entity_name"),
                "refresh_meta": bool(job.get("refresh_meta")),
                "created_by": by,
                "thread_id": job.get("thread_id"),
            }
            rem_path = _reminders_path(root)
            rem_path.parent.mkdir(parents=True, exist_ok=True)
            with _LOCK, rem_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rem, ensure_ascii=False, default=str) + "\n")
            updates = {
                "status": "executed",
                "result": job.get("note") or job.get("title") or "Reminder fired",
                "error": None,
                "executed_at": now_iso,
                "updated_at": now_iso,
            }
        else:
            raise ValueError(f"unsupported action: {action!r}")
    except Exception as e:
        now_iso = _now_iso()
        updates = {
            "status": "failed",
            "error": str(e)[:300],
            "executed_at": now_iso,
            "updated_at": now_iso,
        }

    with _LOCK:
        jobs = _load_jobs(root)
        target = next((j for j in jobs if j.get("id") == job_id), None)
        if target is None:
            return {**job, **updates}
        target.update(updates)
        _save_jobs(root, jobs)
        return dict(target)


def tick_once(root: Path, *, now: datetime | None = None, executor=None) -> list[dict]:
    """Execute all scheduled jobs whose run_at <= now and return the processed jobs."""
    root = Path(root)
    now_dt = now or datetime.now()
    if now_dt.tzinfo is not None:
        now_dt = now_dt.astimezone().replace(tzinfo=None)

    due: list[dict] = []
    with _LOCK:
        for j in _load_jobs(root):
            if j.get("status") != "scheduled":
                continue
            try:
                run_dt = _parse_run_at(j.get("run_at"))
            except ValueError:
                continue
            if run_dt <= now_dt:
                due.append(dict(j))
    due.sort(key=lambda j: (str(j.get("run_at") or ""), str(j.get("created_at") or "")))

    processed: list[dict] = []
    for j in due:
        processed.append(execute_job(root, j["id"], by=j.get("created_by") or "owner", executor=executor))
    return processed


def _daemon_loop() -> None:
    while True:
        with _DAEMON_LOCK:
            interval = _DAEMON_STATE.get("interval_sec", 15)
        time.sleep(max(0.05, float(interval)))
        with _DAEMON_LOCK:
            fn = _DAEMON_ROOT_FN
        if fn is None:
            continue
        try:
            r = fn()
            if r is not None:
                tick_once(Path(r))
                if (_DAEMON_STATE.get("ticks", 0) % 4) == 0:
                    try:
                        from core.console import sync_desk
                        # the daily close and settle first; between them, today's numbers on their timer (read-only)
                        if not sync_desk.reconcile_due_brands(Path(r)):
                            sync_desk.refresh_intraday_if_due(Path(r))
                    except Exception:
                        pass
            with _DAEMON_LOCK:
                _DAEMON_STATE["last_tick_at"] = _now_iso()
                _DAEMON_STATE["ticks"] = int(_DAEMON_STATE["ticks"]) + 1
                _DAEMON_STATE["last_error"] = None
        except Exception as e:
            with _DAEMON_LOCK:
                _DAEMON_STATE["last_tick_at"] = _now_iso()
                _DAEMON_STATE["ticks"] = int(_DAEMON_STATE["ticks"]) + 1
                _DAEMON_STATE["last_error"] = str(e)[:300]


def start_daemon(get_root_fn: Callable[[], Path | str | None], *, interval_sec: int = 15) -> threading.Thread:
    """Start (or retarget) the singleton background scheduler daemon thread."""
    global _DAEMON_THREAD, _DAEMON_ROOT_FN
    clean_interval = interval_sec if isinstance(interval_sec, int) and interval_sec >= 1 else max(0.05, float(interval_sec))
    with _DAEMON_LOCK:
        _DAEMON_ROOT_FN = get_root_fn
        _DAEMON_STATE["interval_sec"] = clean_interval
        if _DAEMON_THREAD is not None and _DAEMON_THREAD.is_alive():
            _DAEMON_STATE["running"] = True
            return _DAEMON_THREAD
        th = threading.Thread(target=_daemon_loop, name="copilot-scheduler", daemon=True)
        _DAEMON_THREAD = th
        _DAEMON_STATE["running"] = True
        th.start()
        return th


def daemon_status() -> dict:
    """Return a snapshot copy of the scheduler daemon state."""
    with _DAEMON_LOCK:
        return dict(_DAEMON_STATE)
