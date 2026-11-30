"""Today so far: a live, read-only snapshot of the current day for the Today screen.

The warehouse only keeps whole days (up to yesterday), so rules and memory never learn from half a day. This module keeps
today apart: one read-only Meta read for the account's numbers so far today, plus today's store orders so far.

Meta, in this order:
  1. a read-only Meta token (META_ACCESS_TOKEN in the brand's .env): one GET to the Graph API through the same guarded
     client as the history pull (core/connect/meta_pull.py: GET only, a token with write scopes is refused). No AI model.
  2. otherwise the Meta connector in the owner's Claude (a headless Claude run with one read tool), where Claude is here.
Store: whichever source the brand uses (store_api.today_totals): Shopify, WooCommerce, its own orders API, or Metabase
with a key. An export or a Metabase opened in a signed-in browser can only be read overnight; the store side then waits.
The snapshot lives in outputs/live/today.json and is never merged into meta/ or the warehouse.

    GET  /api/today/live   -> the last snapshot (stale when it is from an earlier day) and the refresh state
    POST /api/today/live   -> start a refresh (editor and up); poll GET until state is no longer "running"
"""

from __future__ import annotations

import copy
import json
import os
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


def _totals(t: dict) -> dict:
    s, rev, pu, imp, lc = t["spend"], t["purchase_value"], t["purchases"], t["impressions"], t["link_clicks"]
    return {"spend": round(s, 2), "revenue": round(rev, 2), "purchases": int(pu),
            "impressions": int(imp), "link_clicks": int(lc),
            "roas": round(rev / s, 2) if s else None, "cpa": round(s / pu, 0) if pu else None,
            "cpm": round(s * 1000 / imp, 0) if imp else None,
            "cpc": round(s / lc, 1) if lc else None,
            "ctr": round(lc * 100 / imp, 2) if imp else None,
            "cvr": round(pu * 100 / lc, 2) if lc else None,
            "aov": round(rev / pu, 0) if pu else None}


KEYS = ("spend", "purchase_value", "purchases", "impressions", "link_clicks")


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
    return _totals({k: sum(_num(r.get(k)) for r in rows) for k in KEYS})


def meta_today_api(account_id: str, token: str, day: date, transport=None) -> dict:
    """Today's account totals so far through the Graph API with a read-only token (no AI model). The token's scopes are
    checked first and a token that can write is refused, exactly as the history pull does."""
    from core.connect import meta_pull as mp  # noqa: PLC0415
    client = mp.GraphClient(token, transport=transport, log=lambda *_: None, max_retries=3)
    mp.check_token(client, token)
    act = account_id if str(account_id).startswith("act_") else f"act_{account_id}"
    client.step = "live_today"
    rows = list(client.paged(f"{act}/insights", {"level": "account", "time_increment": "1",
                                                 "time_range": json.dumps({"since": day.isoformat(), "until": day.isoformat()}),
                                                 "fields": "spend,impressions,clicks,inline_link_clicks,actions,action_values"}))
    ms = [mp.metrics(r) for r in rows]
    return _totals({k: sum(_num(m.get(k)) for m in ms) for k in KEYS})


def meta_route(root: Path, has_claude) -> dict:
    """How today's Meta numbers can be read here: {"route": "api" | "claude" | None, ...}. The token wins: no AI needed."""
    from core.connect import connections  # noqa: PLC0415
    conn = connections.load(Path(root))
    acct = (conn.get("meta") or {}).get("account_id") or ""
    token = os.environ.get("META_ACCESS_TOKEN") or connections.env(Path(root)).get("META_ACCESS_TOKEN")
    if token and acct:
        return {"route": "api", "account": acct, "token": token, "label": "Meta API, read-only token"}
    if acct and has_claude():
        return {"route": "claude", "account": acct, "label": "Meta connector in Claude"}
    if not acct:
        return {"route": None, "why": "Add the ad account id (act_...) to connections.yaml to read today's numbers."}
    return {"route": None, "why": "Add a read-only Meta token (META_ACCESS_TOKEN) to this brand's .env to read today's numbers. "
                                  "Where Claude is installed, the Meta connector in Claude works too."}


def store_today(root: Path, day: date) -> tuple[dict | None, str | None]:
    """Today's store orders so far from the brand's store source, and a note when they cannot be read now."""
    try:
        from core.connect import connections, store_api  # noqa: PLC0415
        res = store_api.today_totals(Path(root), connections.load(Path(root)), day)
        if res is None:
            return None, "This store's orders load overnight."
        return res, None
    except Exception as e:  # noqa: BLE001  (a key missing or the store refusing: the Meta side still shows)
        return None, f"Store not read: {str(e)[:160]}"


def refresh(root: Path, runner=None, wait: bool = False, transport=None) -> dict:
    """Start a read of today so far. runner (tests) stands in for the Claude route, transport for the Graph API."""
    from core.act import mcp_runner  # noqa: PLC0415
    root = Path(root)
    run = runner or mcp_runner
    with _lock:
        if STATE["state"] == "running":
            return snapshot(root)
        try:
            how = meta_route(root, (lambda: True) if runner else (lambda: bool(run.find_claude())))
        except Exception as e:  # noqa: BLE001  (a broken connections.yaml)
            how = {"route": None, "why": f"{type(e).__name__}: {str(e)[:160]}"}
        if not how["route"]:
            STATE.update(state="failed", message=how["why"], finished=datetime.now().isoformat(timespec="seconds"))
            return snapshot(root)
        STATE.update(state="running", message=f"Reading today's numbers from Meta (read only, {how['label']})…",
                     started=datetime.now().isoformat(timespec="seconds"), finished=None)

    def job():
        day = date.today()
        try:
            cost, secs = None, None
            if how["route"] == "api":
                t0 = time.time()
                meta = meta_today_api(how["account"], how["token"], day, transport)
                secs = round(time.time() - t0, 1)
            else:   # run_pull meters and budget-gates the Claude call itself
                item = meta_item(root, day)
                res, r = [], {}
                for attempt in (1, 2, 3):   # the Meta connector is sometimes still loading when a headless Claude starts
                    r = run.run_pull([item], cwd=root, timeout=300, model=mcp_runner.model_for(root))
                    res = r.get("results") or []
                    if res or r.get("waiting") == "budget" or runner or attempt == 3:
                        break
                    STATE.update(message=f"Meta was still connecting; trying again ({attempt + 1} of 3)…")
                    time.sleep(10 * attempt)   # the connector can take ~20 s to load in a fresh session
                if not res:
                    raise RuntimeError((r.get("error") or "Meta returned nothing")
                                       + ". A read-only Meta token (META_ACCESS_TOKEN) reads today without Claude.")
                meta = meta_totals(res[0]["text"])
                cost, secs = r.get("cost_usd"), r.get("seconds")
            store, note = store_today(root, day)
            snap = {"date": day.isoformat(), "as_of": datetime.now().isoformat(timespec="minutes"), "meta": meta,
                    "meta_source": how["label"], "store": store, "store_note": note, "cost_usd": cost, "seconds": secs}
            p = _path(root)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(snap, indent=2), encoding="utf-8")
            STATE.update(state="done", message=f"Today so far, as of {snap['as_of'][11:16]}.")
        except Exception as e:  # noqa: BLE001
            STATE.update(state="failed", message=f"{type(e).__name__}: {str(e)[:240]}")
        STATE["finished"] = datetime.now().isoformat(timespec="seconds")

    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return snapshot(root)
