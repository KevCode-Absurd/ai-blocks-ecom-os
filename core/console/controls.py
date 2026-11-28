"""Owner controls: the Ads screen (every campaign, ad set and ad with its status and numbers, a Pause or Turn on per
row), the refresh button, and the always-on agent's on/off switch.

    GET  /api/ads                       the tree: status, spend last day / 7 days, purchases, ROAS, POAS; recent changes
    POST /api/controls {level, entity_id, action: pause|restart, why?}   the owner's change: a ticket, approved, executed
    GET  /api/controls                  recent owner changes (newest first)
    POST /api/ads/refresh               rebuild the warehouse from the files on disk (background); GET /api/ads/refresh
    POST /api/refresh/meta              the same pull, for any screen; POST /api/ads/rebuild: the local rebuild only
    POST /api/controls/check            read-only: can a headless Claude reach the Meta connector? (one campaign read)
    GET  /api/agent/state   POST /api/agent/state {on}

A press is a ticket `OC-...` in the decision ledger: `approved` by the owner (channel console, source owner_control),
then ONE executor, `execute()`, decides what happens, always through core.act.deploy:
    act.dry_run true            deploy.execute(dry_run=True): the exact plan goes to outputs/act/dry_run/<ticket>.json,
                                nothing is sent. Result: "dry run: would pause <name>".
    dry_run false + route mcp   deploy.execute with no executor queues the exact connector call (ads_update_entity
                                status PAUSED, or ads_activate_entity to turn on) in outputs/act/mcp_queue.json. If the
                                claude CLI is on this computer, a background thread then runs that one call through
                                core.act.mcp_runner (`claude -p`, one allowed tool), reads the entity back from Meta, and
                                records it with deploy.record_receipt (the `core.act receipt` path: executed + verified
                                outcome, queue entry removed). Ticket: running -> done | failed. Without the CLI it stays
                                queued for the nightly Claude run ("waiting for the agent").
    dry_run false + route api   not sent. TODO: deploy.ApiExecutor(META_WRITE_TOKEN) once the owner has a write token
                                and says go live; until then the ticket is marked "not sent".
The console process itself never calls Meta; only the spawned Claude session does, and only with dry run off. Every
ticket and each later state is a line in outputs/act/controls.jsonl (the newest line per ticket wins).
"""

from __future__ import annotations

import json
import secrets
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from core import trace
from core.console import api

LEVELS = {"campaign": "campaign", "adset": "adset", "ad_set": "adset", "ad": "ad"}
ACTIONS = {"pause": "pause", "restart": "restart", "turn_on": "restart", "unpause": "restart"}
VERB = {"pause": "pause", "restart": "turn on"}
BANNER = ("Dry run is on. Buttons record what would change. With dry run off, a click starts Claude, which pauses or "
          "turns on the ad through your Meta connector and checks it took.")
RUNNING: dict[str, threading.Thread] = {}     # ticket id -> the live call's thread (tests join it)
_log_lock = threading.Lock()
REFRESH = {"state": "idle", "started": None, "finished": None, "message": "", "mode": None}


def _log_path(root: Path) -> Path:
    return Path(root) / "outputs" / "act" / "controls.jsonl"


def config(root: Path) -> dict:
    """act.dry_run from the brand's tuning (true unless the owner said go live) and the Meta route from connections.yaml."""
    from core.act import refresh  # noqa: PLC0415
    from core.connect import connections  # noqa: PLC0415
    s = refresh.settings(root)
    try:
        meta = connections.load(root).get("meta") or {}
    except Exception:  # noqa: BLE001
        meta = {}
    r = str(meta.get("route") or s.get("route") or "mcp").lower()
    route = "api" if r in ("api", "token") else "mcp"
    return {"dry_run": bool(s.get("dry_run", True)), "route": route, "account_id": str(meta.get("account_id") or "")}


# ------------------------------------------------------------------ the Ads screen's data

def _q(con, sql: str, args=()) -> pd.DataFrame:
    try:
        return con.execute(sql, list(args)).df()
    except Exception:  # noqa: BLE001  (a brand without that raw table yet)
        return pd.DataFrame()


def _s(v) -> str | None:
    """A text cell, or None for a missing one (pandas gives NaN, which is not valid JSON)."""
    if v is None or (isinstance(v, float) and v != v):
        return None
    return str(v)


def controls(root: Path, limit: int = 50) -> list[dict]:
    p = _log_path(root)
    if not p.exists():
        return []
    latest: dict = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            t = json.loads(line)
        except ValueError:
            continue
        latest.pop(t.get("ticket_id"), None)       # re-insert: a later state moves the ticket to its newest place
        latest[t.get("ticket_id")] = t
    return list(latest.values())[::-1][:limit]


def _append(root: Path, t: dict) -> None:
    p = _log_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _log_lock, p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(t, ensure_ascii=False, default=str) + "\n")


def ads(root: Path) -> dict:
    root = Path(root)
    cfg = config(root)
    con = api._ro(root)  # noqa: SLF001
    try:
        to = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        if to is None:
            raise ValueError("No Meta days in the warehouse yet.")
        to = str(to)[:10]
        frm = str(pd.Timestamp(to) - pd.Timedelta(days=6))[:10]
        camps = _q(con, "SELECT campaign_id AS id, campaign_name AS name, status, effective_status AS eff, "
                        "try_cast(daily_budget AS DOUBLE) AS budget FROM raw.meta_campaigns")
        sets = _q(con, "SELECT adset_id AS id, adset_name AS name, campaign_id, status, effective_status AS eff, "
                       "try_cast(daily_budget AS DOUBLE) AS budget FROM raw.meta_adsets")
        adsd = _q(con, "SELECT ad_id AS id, ad_name AS name, adset_id, campaign_id, status, effective_status AS eff FROM raw.meta_ads")
        m = con.execute("""SELECT level, entity_id, any_value(entity_name) AS name, any_value(campaign_id) AS cid, any_value(adset_id) AS sid, date, CAST(sum(spend) AS DOUBLE) spend,
                CAST(sum(purchases) AS DOUBLE) purchases, CAST(sum(purchase_value) AS DOUBLE) purchase_value
            FROM main.meta_daily_insights WHERE level IN ('campaign','adset','ad') AND date BETWEEN ? AND ?
            GROUP BY level, entity_id, date""", [frm, to]).df()
        ratio, win = api._gp_ratio(con, frm, to)  # noqa: SLF001
    finally:
        con.close()
    poas = win is not None
    if not m.empty:
        m = api._with_gp(m, ratio, win)  # noqa: SLF001
        m["y"] = m.spend.where(m.date == to, 0.0)
        g = m.groupby(["level", "entity_id"]).agg(name=("name", "last"), cid=("cid", "last"), sid=("sid", "last"), spend=("spend", "sum"), y=("y", "sum"),
                                                  purchases=("purchases", "sum"), value=("purchase_value", "sum"),
                                                  gp=("gross_profit", "sum"))
        met = {k: r for k, r in zip(g.index, g.to_dict("records"))}
    else:
        met = {}
    # read-only: each entity's spend per day over the 7 days, for the Ads table's inline sparklines
    days7 = [str(pd.Timestamp(frm) + pd.Timedelta(days=i))[:10] for i in range(7)]
    ser = {}
    if not m.empty:
        for (lv, eid), grp in m.groupby(["level", "entity_id"]):
            by = {str(dt)[:10]: float(sv or 0) for dt, sv in zip(grp.date, grp.spend)}
            ser[(lv, str(eid))] = [round(by.get(dd, 0.0), 2) for dd in days7]
    last = {}
    for c in controls(root, 500)[::-1]:
        last[(c.get("level"), str(c.get("entity_id")))] = {k: c.get(k) for k in ("ticket_id", "at", "action", "status", "result")}

    rows = []

    def add(level: str, df: pd.DataFrame, parent_col: str | None):
        for r in df.to_dict("records"):
            eid = str(r["id"])
            x = met.pop((level, eid), None) or {}
            sp = float(x.get("spend") or 0)
            rows.append({"id": eid, "level": level, "name": _s(r.get("name")) or _s(x.get("name")) or eid,
                         "parent": _s(r.get(parent_col)) if parent_col else None,
                         "campaign_id": (_s(r.get("campaign_id")) or eid) if level != "campaign" else eid,
                         "status": _s(r.get("status")), "effective": _s(r.get("eff")) or _s(r.get("status")),
                         "budget": api._num(r.get("budget"), 0),  # noqa: SLF001
                         "y_spend": api._num(x.get("y"), 0), "spend": api._num(sp, 0),  # noqa: SLF001
                         "purchases": api._num(x.get("purchases"), 1), "revenue": api._num(x.get("value"), 0),  # noqa: SLF001
                         "roas": api._num(api._div(x.get("value"), sp)),  # noqa: SLF001
                         "poas": api._num(api._div(x.get("gp"), sp)) if poas else None,  # noqa: SLF001
                         "last_control": last.get((level, eid)), "d7": ser.get((level, eid)) if any(ser.get((level, eid)) or []) else None})

    add("campaign", camps, None)
    add("adset", sets, "campaign_id")
    add("ad", adsd, "adset_id")
    for (level, eid), x in met.items():   # spent in the window but missing from the entity tables: show, no button
        if level in ("campaign", "adset", "ad") and x.get("spend"):
            parent = _s(x.get("sid")) if level == "ad" else _s(x.get("cid")) if level == "adset" else None
            rows.append({"id": eid, "level": level, "name": _s(x.get("name")) or eid, "parent": parent,
                         "campaign_id": _s(x.get("cid")) or (eid if level == "campaign" else None),
                         "status": None, "effective": "UNKNOWN", "budget": None, "y_spend": api._num(x.get("y"), 0),  # noqa: SLF001
                         "spend": api._num(x.get("spend"), 0), "purchases": api._num(x.get("purchases"), 1),  # noqa: SLF001
                         "revenue": api._num(x.get("value"), 0), "roas": api._num(api._div(x.get("value"), x.get("spend"))),  # noqa: SLF001
                         "poas": api._num(api._div(x.get("gp"), x.get("spend"))) if poas else None,  # noqa: SLF001
                         "last_control": None, "d7": ser.get((level, eid))})
    counts = {lv: sum(1 for r in rows if r["level"] == lv) for lv in ("campaign", "adset", "ad")}
    keep = {"id", "level", "name"}
    rows = [{k: v for k, v in r.items() if k in keep or v not in (None, 0, 0.0)} for r in rows]   # a missing number is 0
    return {"to": to, "from": frm, "dry_run": cfg["dry_run"], "route": cfg["route"], "banner": BANNER if cfg["dry_run"] else None,
            "poas": poas, "breakeven_roas": api.breakeven(root), "rows": rows, "counts": counts, "days7": days7,
            "controls": controls(root, 20), "refresh": refresh_status(root), "check": last_check(root)}


# ------------------------------------------------------------------ the owner's change

def _entity(root: Path, level: str, entity_id: str) -> dict:
    tbl, idc, namec = {"campaign": ("meta_campaigns", "campaign_id", "campaign_name"),
                       "adset": ("meta_adsets", "adset_id", "adset_name"), "ad": ("meta_ads", "ad_id", "ad_name")}[level]
    con = api._ro(root)  # noqa: SLF001
    try:
        r = con.execute(f"SELECT {namec}, status, effective_status FROM raw.{tbl} WHERE {idc} = ?", [entity_id]).fetchone()  # noqa: S608
    finally:
        con.close()
    if not r:
        raise ValueError(f"no {level} {entity_id} in the warehouse")
    return {"name": r[0] or entity_id, "status": r[1], "effective": r[2]}


def _seven(root: Path, level: str, entity_id: str) -> dict:
    d = ads(root)
    r = next((x for x in d["rows"] if x["level"] == level and x["id"] == entity_id), None) or {}
    return {k: r.get(k) for k in ("y_spend", "spend", "purchases", "revenue", "roas", "poas")} | {"from": d["from"], "to": d["to"]}


@trace.traced("button:owner_control", inputs=lambda root, body, by="owner", *a, **k: {k2: (body or {}).get(k2) for k2 in ("level", "entity_id", "action")} | {"by": by})
def create(root: Path, body: dict, by: str = "owner", executor=None) -> dict:
    """The owner pressed Pause or Turn on: write the ticket, approve it (the owner pressed it), run the executor."""
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    root = Path(root)
    level = LEVELS.get(str(body.get("level", "")))
    action = ACTIONS.get(str(body.get("action", "")))
    eid = str(body.get("entity_id") or "").strip()
    if not level or not action or not eid.isdigit():
        raise ValueError("give level (campaign, adset, ad), a numeric entity_id and action pause or restart")
    ent = _entity(root, level, eid)
    if str(ent["status"]).upper() in ("ARCHIVED", "DELETED"):
        raise ValueError(f"{ent['name']} is {str(ent['status']).lower()}: it cannot be paused or turned on")
    if action == "pause" and str(ent["status"]).upper() == "PAUSED":
        raise ValueError(f"{ent['name']} is already paused")
    if action == "restart" and str(ent["status"]).upper() == "ACTIVE":
        raise ValueError(f"{ent['name']} is already on")
    tid = f"OC-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    t = {"ticket_id": tid, "at": datetime.now().isoformat(timespec="seconds"), "by": by, "source": "owner_control",
         "action": action, "level": level, "entity_id": eid, "entity_name": ent["name"],
         "status_before": ent["status"], "effective_before": ent["effective"], "why": str(body.get("why") or "")[:300],
         "seven_day": _seven(root, level, eid)}
    con = api._rw(root)  # noqa: SLF001
    try:
        append_event(con, ticket_id=tid, event_type="approved", actor=by,
                     payload={"why": t["why"] or f"Owner pressed {VERB[action].capitalize()} on the Ads screen",
                              "channel": "console", "source": "owner_control", "action": action, "level": level,
                              "entity_id": eid, "entity_name": ent["name"]})
        try:
            t.update(execute(con, root, t, executor=executor))
        except Exception as e:  # noqa: BLE001  (the ticket is kept, marked failed, never retried blindly)
            t.update(status="failed", result=f"not made: {type(e).__name__}: {str(e)[:200]}")
        append_event(con, ticket_id=tid, event_type="note", actor="owner_control",
                     payload={"kind": "owner_control", "status": t["status"], "result": t["result"],
                              "action": action, "entity_name": ent["name"], "calls": len(t.get("calls") or [])})
    finally:
        con.close()
    _append(root, t)
    if t.get("status") == "running":
        th = threading.Thread(target=_finish_live, args=(root, dict(t)), daemon=True)
        RUNNING[tid] = th
        th.start()
    return t


def execute(con, root: Path, t: dict, cfg: dict | None = None, executor=None) -> dict:
    """The one executor for owner changes. It never calls Meta itself: dry run writes the plan, the connector route
    queues the call for a Claude session with the Meta connector, and the token route is not wired yet (TODO)."""
    from core.act import deploy, refresh  # noqa: PLC0415
    cfg = cfg or config(root)
    verb = VERB[t["action"]]
    live = refresh.live_entity(con, t["level"], t["entity_id"])
    plan = deploy.build({**t, "level": t["level"]}, live, cfg["account_id"])
    prepared = {"status": "ready", "plan": asdict(plan)}
    calls = [{"tool": c["tool"], "args": {k: v for k, v in c["args"].items()}} for c in plan.mcp]
    if cfg["dry_run"]:
        r = deploy.execute(con, root, prepared, dry_run=True, actor=t.get("by", "owner"), entity_name=t["entity_name"])
        if not r.get("dry_run"):
            return {"status": "failed", "dry_run": True, "route": cfg["route"], "calls": calls, "result": f"not recorded: {r.get('why')}"}
        return {"status": "dry_run", "dry_run": True, "route": cfg["route"], "calls": calls,
                "result": f"dry run: would {verb} {t['entity_name']}"}
    if cfg["route"] == "mcp":
        r = deploy.execute(con, root, prepared, dry_run=False, executor=None, actor=t.get("by", "owner"),
                           entity_name=t["entity_name"])
        if not r.get("queued"):
            return {"status": "failed", "dry_run": False, "route": "mcp", "calls": calls, "result": f"not queued: {r.get('why')}"}
        c = calls[0] if calls else {}
        from core.act import mcp_runner  # noqa: PLC0415
        if mcp_runner.find_claude():         # a click starts Claude now (background thread, see _finish_live)
            return {"status": "running", "dry_run": False, "route": "mcp", "calls": calls,
                    "result": f"running: Claude is {('pausing' if t['action'] == 'pause' else 'turning on')} {t['entity_name']} in Meta"}
        return {"status": "waiting_for_agent", "dry_run": False, "route": "mcp", "calls": calls,
                "result": f"waiting for the agent: {c.get('tool')} on {t['level']} {t['entity_id']}"
                          f"{' ' + c['args'].get('fields', '') if c.get('args', {}).get('fields') else ''}"}
    # route api: TODO wire deploy.execute(con, root, prepared, dry_run=False, executor=deploy.ApiExecutor(token)) once
    # the brand has META_WRITE_TOKEN and the owner has said go live. Guarded: nothing is sent from here today.
    if executor is not None:
        raise ValueError("the token route is not wired for owner controls yet")
    return {"status": "not_sent", "dry_run": False, "route": "api", "calls": calls,
            "result": f"not sent: the token route is not wired for owner changes yet. Would {verb} {t['entity_name']}."}


# ------------------------------------------------------------------ refresh data

def refresh_status(root: Path) -> dict:
    from core.act import mcp_runner  # noqa: PLC0415
    s = None
    p = Path(root) / "outputs" / "sync" / "last_sync.json"
    try:
        s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        s = None
    mcp = config(root)["route"] == "mcp"
    live = mcp and bool(mcp_runner.find_claude())
    return {**REFRESH, "last_refreshed": (s or {}).get("finished"), "last_mode": (s or {}).get("mode"), "pulls_meta": live or not mcp,
            "note": ("Starts Claude on this computer, which reads the new days from your Meta connector (read only, "
                     "nothing is changed), then loads them into the warehouse. Takes a few minutes." if live else
                     "Meta numbers come in through the Meta connector in the nightly Claude run (the claude app is not "
                     "on this computer). This button rebuilds the warehouse from the files already here.") if mcp else
                    "This button pulls new days from Meta (read only) and rebuilds the warehouse."}


def _max_dates(root: Path) -> dict:
    try:
        con = api._ro(root)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return {}
    try:
        return {lv: str(d)[:10] for lv, d in con.execute("SELECT level, max(date) FROM main.meta_daily_insights GROUP BY 1").fetchall()}
    except Exception:  # noqa: BLE001
        return {}
    finally:
        con.close()


def refresh(root: Path, local: bool = False, runner=None, wait: bool = False) -> dict:
    """Refresh data. Route mcp with the claude CLI here: a headless Claude makes the sync plan's read-only Meta calls,
    Python saves each result as returned (meta/incoming/) and runs the incremental sync. Without the CLI, or with
    local=True ("Rebuild from files"), only the local rebuild runs. If the pull fails, the local rebuild runs anyway."""
    from core.act import mcp_runner  # noqa: PLC0415
    root = Path(root)
    if REFRESH["state"] == "running":
        return refresh_status(root)
    route = config(root)["route"]
    run = runner or mcp_runner
    pull = not local and route == "mcp" and bool(run.find_claude())
    local_only = local or (route == "mcp" and not pull)

    def step(msg: str, stage: str) -> None:
        REFRESH.update(message=msg, stage=stage)

    @trace.traced("button:refresh_data", root=root, inputs={"pull": pull, "local": local_only})
    def job():
        from core.connect.sync import sync  # noqa: PLC0415
        with api._build_lock:  # noqa: SLF001
            REFRESH.update(state="running", started=datetime.now().isoformat(timespec="seconds"), finished=None, stage="started",
                           mode="meta pull" if pull else "local rebuild" if local_only else "sync", pull=None)
            before = _max_dates(root)
            note = ""
            try:
                fell_back = False
                if pull:
                    step("Planning what to read from Meta…", "plan")
                    sync(root, plan_only=True)                                  # = python -m core.pack sync <brand> --plan
                    plan = json.loads((root / "outputs" / "sync" / "meta_mcp_plan.json").read_text(encoding="utf-8"))
                    items = [i for i in plan["items"] if not i.get("backfill")]   # a month backfill is too big for one session
                    step(f"Claude is reading {len(items)} things from Meta (read only)…", "pulling")
                    r = run.run_pull(items, cwd=root, timeout=600, model=mcp_runner.model_for(root))
                    saved = 0
                    if r.get("results"):
                        from core.connect import mcp_capture  # noqa: PLC0415
                        for x in r["results"]:
                            sfx = "" if x["page"] == 1 else f"_c{x['page']}"
                            mcp_capture.capture(root, x["item"], x["text"], part=x["part"], suffix=sfx)
                            saved += 1
                    REFRESH["pull"] = {"ok": r.get("ok"), "calls": len(items), "saved": saved, "seconds": r.get("seconds"),
                                       "cost_usd": r.get("cost_usd"), "error": r.get("error"),
                                       "unmatched": len(r.get("unmatched") or []), "refused_tools": r.get("refused_tools"), "skipped_backfill": len(plan["items"]) - len(items)}
                    if not r.get("ok") and not saved:
                        fell_back = True
                        note = f"Meta pull failed ({r.get('error')}); rebuilt from the files here instead."
                    elif not r.get("ok"):
                        note = f"Meta pull partly worked ({saved} of {len(items)}): {r.get('error')}."
                step("Loading the warehouse…", "loading")
                s = sync(root, no_fetch=local_only or fell_back)
                after = _max_dates(root)
                rows = sum((s.get("loaded") or {}).values()) if isinstance(s.get("loaded"), dict) else None
                REFRESH["result"] = {"rows_loaded": rows, "max_dates_before": before, "max_dates_after": after}
                wait_ = s.get("waiting_on_owner") or []
                head = ("Pulled from Meta and loaded" if pull and not fell_back else "Rebuilt from the files here")
                REFRESH.update(state="failed" if fell_back else "done", stage="done",
                               message=(note + " " if note else "") + f"{head}: {rows if rows is None else format(rows, ',')} rows, Meta days to {after.get('account', '?')}."
                               + (" Waiting on you: " + "; ".join(map(str, wait_))[:200] if wait_ else ""))
            except BaseException as e:  # noqa: BLE001
                REFRESH.update(state="failed", stage="done", message=f"{type(e).__name__}: {str(e)[:200]}")
            REFRESH["finished"] = datetime.now().isoformat(timespec="seconds")
            _log_refresh(root)
            trace.current().outcome("failed" if REFRESH.get("state") == "failed" else "done", REFRESH.get("message"),
                                    pull=REFRESH.get("pull"), result=REFRESH.get("result"))

    REFRESH.update(state="running", message="Starting…", stage="started", result=None, pull=None)
    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return refresh_status(root)


def _log_refresh(root: Path) -> None:
    """One line per refresh in outputs/sync/refresh_log.jsonl (the Log reads the sync log; this keeps the pull's cost)."""
    p = Path(root) / "outputs" / "sync" / "refresh_log.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({k: REFRESH.get(k) for k in ("started", "finished", "state", "mode", "message", "pull", "result")},
                           default=str) + "\n")


# ------------------------------------------------------------------ the always-on agent's switch

def agent_state(root: Path) -> dict:
    from core.alwayson import store, worker  # noqa: PLC0415
    root = Path(root)
    cfg = config(root)
    k = worker.knobs(root)
    base = {"dry_run": cfg["dry_run"], "send": k["send"], "route": cfg["route"]}
    if not (root / "alwayson.db").exists():
        return {"ready": False, "on": False, **base, "last_tick": None, "next_run": None, "next_daily": None}
    con = store.connect(root)
    try:
        on = store.is_on(con)
        nxt = con.execute("SELECT kind, name, due_at FROM timers WHERE status='pending' ORDER BY due_at LIMIT 1").fetchone()
        daily = con.execute("SELECT kind, due_at FROM timers WHERE status='pending' AND kind='job:daily' ORDER BY due_at LIMIT 1").fetchone()
        changed = store.get(con, "agent_on_changed")
    finally:
        con.close()
    lt = None
    p = root / "outputs" / "alwayson" / "last_tick.json"
    try:
        lt = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        lt = None
    from core.console.agent import _label  # noqa: PLC0415
    return {"ready": True, "on": on, **base,
            "last_tick": {"at": lt.get("at"), "skipped": lt.get("skipped"), "runs": len(lt.get("runs") or [])} if lt else None,
            "next_run": {"at": nxt["due_at"], "label": _label(nxt["kind"])} if nxt else None,
            "next_daily": {"at": daily["due_at"], "label": _label(daily["kind"])} if daily else None,
            "changed": json.loads(changed) if changed else None}


def set_agent_state(root: Path, on: bool, by: str = "owner") -> dict:
    from core.alwayson import memory, store  # noqa: PLC0415
    root = Path(root)
    if not (root / "alwayson.db").exists():
        raise ValueError("set up the always-on agent first (Agent screen)")
    con = store.connect(root)
    try:
        store.set_on(con, bool(on))
        store.put(con, "agent_on_changed", json.dumps({"at": store.iso(store.now()), "by": by, "on": bool(on)}))
    finally:
        con.close()
    with (memory.folder(root) / "progress" / "_instructions_log.md").open("a", encoding="utf-8") as f:
        f.write(f"- {datetime.now().strftime('%Y-%m-%d %H:%M')} always-on agent turned {'on' if on else 'off'} by {by}\n")
    return agent_state(root)


# ------------------------------------------------------------------ dry run off + route mcp: Claude makes the call now

@trace.traced("button:owner_control_live", inputs=lambda root, t, *a, **k: {k2: t.get(k2) for k2 in ("ticket_id", "action", "level", "entity_id")})
def _finish_live(root: Path, t: dict, runner=None) -> dict:
    """Run the queued call through `claude -p`, read the entity back, record the receipt. Never raises."""
    from core.act import deploy, mcp_runner  # noqa: PLC0415
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    run = runner or mcp_runner
    root = Path(root)
    tid, name = t["ticket_id"], t["entity_name"]
    done_word = "Paused" if t["action"] == "pause" else "Turned on"
    try:
        call = (t.get("calls") or [None])[0]
        if not call:
            raise ValueError("no call in the plan")
        acct = call["args"]["ad_account_id"]
        model = mcp_runner.model_for(root)
        r = run.run_call(call["tool"], call["args"], cwd=root, model=model)
        rb = run.read_status(acct, t["level"], t["entity_id"], cwd=root, model=model)
        live = rb.get("live") or {}
        shows = live.get("effective_status") or live.get("status")
        receipt = {"call": {k: r.get(k) for k in ("ok", "tool", "response", "error", "seconds", "cost_usd")},
                   "readback": {k: rb.get(k) for k in ("ok", "live", "error", "seconds")}}
        con = api._rw(root)  # noqa: SLF001
        try:
            if r["ok"]:
                v = deploy.record_receipt(con, root, tid, receipt, {"status": live.get("status"),
                                                                    "effective_status": live.get("effective_status")})
                if rb["ok"] and v.get("verified"):
                    t.update(status="done", result=f"{done_word} {name} in Meta (checked: {shows})")
                elif rb["ok"]:
                    t.update(status="done", result=f"{done_word} {name} in Meta, but the check shows {shows}")
                else:
                    t.update(status="done", result=f"{done_word} {name} in Meta (not checked: {rb.get('error')})")
            else:
                q = root / "outputs" / "act" / "mcp_queue.json"   # failed: off the queue, so no later run repeats it unasked
                if q.exists():
                    items = json.loads(q.read_text(encoding="utf-8"))
                    q.write_text(json.dumps([i for i in items if i.get("ticket_id") != tid], indent=2), encoding="utf-8")
                t.update(status="failed", result=f"not made: {r.get('error')}" + (f" (Meta shows {shows})" if shows else ""))
            t["receipt"] = receipt
            append_event(con, ticket_id=tid, event_type="note", actor="owner_control",
                         payload={"kind": "owner_control", "status": t["status"], "result": t["result"],
                                  "action": t["action"], "entity_name": name, "calls": 1, "readback": live})
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001
        t.update(status="failed", result=f"not made: {type(e).__name__}: {str(e)[:200]}")
    t["finished"] = datetime.now().isoformat(timespec="seconds")
    _append(root, t)
    RUNNING.pop(tid, None)
    return t


def wait(ticket_id: str, timeout: float | None = None) -> None:
    th = RUNNING.get(ticket_id)
    if th:
        th.join(timeout)


@trace.traced("button:connector_check", inputs={"read_only": True})
def check(root: Path, runner=None) -> dict:
    """Read-only: one campaign read through a headless Claude and the Meta connector. Allowed with dry run on."""
    import time  # noqa: PLC0415
    from core.act import mcp_runner  # noqa: PLC0415
    root = Path(root)
    run = runner or mcp_runner
    cfg = config(root)
    con = api._ro(root)  # noqa: SLF001
    try:
        r = con.execute("SELECT c.campaign_id, c.campaign_name FROM raw.meta_campaigns c LEFT JOIN (SELECT entity_id, "
                        "sum(spend) s FROM main.meta_daily_insights WHERE level='campaign' GROUP BY 1) m "
                        "ON m.entity_id = c.campaign_id ORDER BY (c.status = 'ACTIVE') DESC, m.s DESC NULLS LAST LIMIT 1").fetchone()
    finally:
        con.close()
    if not r or not cfg["account_id"]:
        raise ValueError("no campaign or ad account id to check with")
    t0 = time.monotonic()
    rb = run.read_status(cfg["account_id"], "campaign", str(r[0]), cwd=root, timeout=150, model=mcp_runner.model_for(root))
    out = {"connected": bool(rb.get("ok")), "seconds": rb.get("seconds") or round(time.monotonic() - t0, 1),
           "campaign": r[1], "campaign_id": str(r[0]), "live": rb.get("live"), "error": rb.get("error"),
           "cost_usd": rb.get("cost_usd"), "model": mcp_runner.model_for(root), "at": datetime.now().isoformat(timespec="seconds"), "read_only": True}
    p = root / "outputs" / "act" / "connector_check.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def last_check(root: Path) -> dict | None:
    p = Path(root) / "outputs" / "act" / "connector_check.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None
