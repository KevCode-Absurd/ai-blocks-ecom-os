"""Today so far: a live, read-only snapshot of the current day for the Today screen.

The warehouse only keeps whole days (up to yesterday), so rules and memory never learn from half a day. This module keeps
today apart: one read-only Meta call for the account's numbers so far today (the same headless Claude + Meta connector the
Refresh data button uses), plus today's store orders when the store can be read without a browser (Metabase with keys).
The snapshot lives in outputs/live/today.json and is never merged into meta/ or the warehouse.

    GET  /api/today/live   -> the last snapshot (stale when it is from an earlier day) and the refresh state
    POST /api/today/live   -> start a refresh (editor and up); poll GET until state is no longer "running"
"""

from __future__ import annotations

import copy
import json
import threading
import time
from datetime import date, datetime
from pathlib import Path

STATE: dict = {"state": "idle", "message": None, "started": None, "finished": None}
_lock = threading.Lock()


def _path(root: Path) -> Path:
    return Path(root) / "outputs" / "live" / "today.json"


def snapshot(root: Path) -> dict:
    p = _path(root)
    try:
        s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        s = None
    today = date.today().isoformat()
    return {"date": today, "snapshot": s, "fresh": bool(s and s.get("date") == today), **STATE}


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def meta_item(root: Path, day: date) -> dict:
    """The sync plan's account-level item, narrowed to one day. Read-only: the same tool and fields as the nightly pull."""
    plan = json.loads((Path(root) / "outputs" / "sync" / "meta_mcp_plan.json").read_text(encoding="utf-8"))
    base = next((i for i in plan["items"] if i.get("item") == "account_daily"), None)
    if not base:
        raise RuntimeError("the sync plan has no account_daily item; run Refresh data once first")
    it = copy.deepcopy(base)
    it["args"]["time_range"] = json.dumps({"since": day.isoformat(), "until": day.isoformat()})
    it["args"]["time_increment"] = "1"
    it["window"] = [day.isoformat(), day.isoformat()]
    it["why"] = "today so far, for the Today screen (not stored in the warehouse)"
    return it


def meta_totals(text: str) -> dict:
    from core.connect import meta_mcp  # noqa: PLC0415
    rows = meta_mcp.insight_rows("account_daily", {"result_raw": text})
    t = {k: sum(_num(r.get(k)) for r in rows) for k in ("spend", "purchase_value", "purchases", "impressions", "link_clicks")}
    s = t["spend"]
    return {"spend": round(t["spend"], 2), "revenue": round(t["purchase_value"], 2), "purchases": int(t["purchases"]),
            "impressions": int(t["impressions"]), "link_clicks": int(t["link_clicks"]),
            "roas": round(t["purchase_value"] / s, 2) if s else None, "cpa": round(s / t["purchases"], 0) if t["purchases"] else None,
            "cpm": round(s * 1000 / t["impressions"], 0) if t["impressions"] else None}


def store_today(root: Path, day: date) -> dict | None:
    """Today's store orders so far, only where the store can be read without a signed-in browser."""
    try:
        from core.connect import connections, metabase  # noqa: PLC0415
        conn = connections.load(Path(root))
        cfg = ((conn or {}).get("store") or {}).get("metabase")
        if not cfg:
            return None
        payload = metabase.pull(cfg, connections.env(Path(root)), day, day)
        rows = [r for r in (payload.get("daily") or []) if str(r[0])[:10] == day.isoformat()]   # [date, sales, orders, ...]
        if not rows:
            return None
        return {"revenue": round(sum(_num(r[1]) for r in rows), 2), "orders": int(sum(_num(r[2]) for r in rows))}
    except Exception:  # noqa: BLE001  (no keys, browser-only Metabase, or a shape we do not know: leave the store side out)
        return None


def refresh(root: Path, runner=None, wait: bool = False) -> dict:
    from core.act import mcp_runner  # noqa: PLC0415
    root = Path(root)
    run = runner or mcp_runner
    with _lock:
        if STATE["state"] == "running":
            return snapshot(root)
        if not runner and not run.find_claude():
            STATE.update(state="failed", message="Claude is not on this computer, so today's numbers cannot be read from Meta.",
                         finished=datetime.now().isoformat(timespec="seconds"))
            return snapshot(root)
        STATE.update(state="running", message="Reading today's numbers from Meta (read only)…",
                     started=datetime.now().isoformat(timespec="seconds"), finished=None)

    def job():
        day = date.today()
        try:
            if True:   # run_pull meters and budget-gates the Claude call itself
                item = meta_item(root, day)
                for attempt in (1, 2, 3):   # the Meta connector is sometimes still loading when a headless Claude starts
                    r = run.run_pull([item], cwd=root, timeout=300, model=mcp_runner.model_for(root))
                    res = (r.get("results") or [])
                    if res or r.get("waiting") == "budget" or runner:
                        break
                    STATE.update(message=f"Meta was still connecting; trying again ({attempt + 1} of 3)…")
                    time.sleep(5 * attempt)
                if not res:
                    raise RuntimeError(r.get("error") or "Meta returned nothing")
                meta = meta_totals(res[0]["text"])
                store = store_today(root, day)
                snap = {"date": day.isoformat(), "as_of": datetime.now().isoformat(timespec="minutes"), "meta": meta, "store": store,
                        "cost_usd": r.get("cost_usd"), "seconds": r.get("seconds")}
                p = _path(root)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(snap, indent=2), encoding="utf-8")
                STATE.update(state="done", message=f"Today so far, as of {snap['as_of'][11:16]}.")
        except Exception as e:  # noqa: BLE001
            STATE.update(state="failed", message=f"{type(e).__name__}: {str(e)[:200]}")
        STATE["finished"] = datetime.now().isoformat(timespec="seconds")

    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return snapshot(root)
