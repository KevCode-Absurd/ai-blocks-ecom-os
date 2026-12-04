"""Owner controls: the Ads screen (every campaign, ad set and ad with its status and numbers, a Pause or Turn on per
row), the refresh button, and the always-on agent's on/off switch.

    GET  /api/ads                       the tree: status, spend last day / 7 days, purchases, ROAS, POAS; recent changes
    POST /api/controls {level, entity_id, action, why?}   the owner's change: a ticket, approved, executed. action:
        pause | restart (turn on) | budget {value: new daily budget in the account currency, campaign or ad set}
        | placements {exclude: ["audience_network:*", "facebook:right_hand_column", ...], an ad set; level "campaign"
          or "account" makes one ticket per live ad set under it} | launch (an ad: copy it and switch the copy on)
    GET  /api/controls                  recent owner changes (newest first)
    POST /api/ads/refresh               rebuild the warehouse from the files on disk (background); GET /api/ads/refresh
    POST /api/refresh/meta              the same pull, for any screen; POST /api/ads/rebuild: the local rebuild only
    POST /api/controls/check            read-only: can a headless Claude reach the Meta connector? (one campaign read)
    GET  /api/agent/state   POST /api/agent/state {on}

A press is a ticket `OC-...` in the decision ledger. First `money_gate()` runs the money rules of validators.py on a
change that adds spend (a budget raise, a launch): the spend cap, +20% in 48 hours, tracking, sale-only winners, and
the budget numbers checked against the brand's data. A block is logged as `blocked` and the press is refused with the
rule's reason. Otherwise it is `approved` by the owner (channel console, source owner_control), then ONE executor,
`execute()`, decides what happens, always through core.act.deploy:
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
ACTIONS = {"pause": "pause", "restart": "restart", "turn_on": "restart", "unpause": "restart", "budget": "budget",
           "placements": "placements", "exclude_placements": "placements", "launch": "launch", "duplicate": "launch"}
VERB = {"pause": "pause", "restart": "turn on", "budget": "change the daily budget of", "placements": "change placements of",
        "launch": "launch a copy of"}
DONE = {"pause": "Paused", "restart": "Turned on", "budget": "Changed the budget of", "placements": "Changed placements of",
        "launch": "Launched a copy of"}
MAX_BUDGET_STEP = 3.0   # a new daily budget more than 3x (or under a third of) the current one is refused as a likely typo
BANNER = ("Dry run is on. Buttons record what would change. With dry run off, a click starts Claude, which makes the "
          "change through your Meta connector and checks it took.")
RUNNING: dict[str, threading.Thread] = {}     # ticket id -> the live call's thread (tests join it)
_LIVE = threading.Lock()   # live changes run one at a time: a bulk apply queues, it never starts ten Claude sessions
_log_lock = threading.Lock()
REFRESH = {"state": "idle", "started": None, "finished": None, "message": "", "mode": None}


def _log_path(root: Path) -> Path:
    return Path(root) / "outputs" / "act" / "controls.jsonl"


_ROUTE: dict = {}   # brand -> (file stamps, (route, account id)): parsing the tuning YAML takes about 0.1 s


def _stamp(p: Path):
    try:
        st = p.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _route(root: Path) -> tuple[str, str]:
    """The Meta route and account id from the tuning files and connections.yaml, worked out again when one changes."""
    from core.engine.workspace import AGENT_DIR  # noqa: PLC0415
    root = Path(root)
    k = str(root.resolve())
    key = tuple(_stamp(p) for p in (AGENT_DIR / "tuning.yaml", root / "tuning.expert.yaml", root / "tuning.yaml",
                                    root / "connections.yaml"))
    hit = _ROUTE.get(k)
    if hit and hit[0] == key:
        return hit[1]
    from core.act import refresh  # noqa: PLC0415
    from core.connect import connections  # noqa: PLC0415
    s = refresh.settings(root)
    try:
        meta = connections.load(root).get("meta") or {}
    except Exception:  # noqa: BLE001
        meta = {}
    r = str(meta.get("route") or s.get("route") or "mcp").lower()
    val = ("api" if r in ("api", "token") else "mcp", str(meta.get("account_id") or ""))
    _ROUTE[k] = (key, val)
    return val


def config(root: Path) -> dict:
    """The Ads Manager mode (read = dry run, read fresh on every call) and the Meta route from connections.yaml."""
    route, account_id = _route(root)
    from core.console import manager  # noqa: PLC0415  (read / draft / publish, set on the Ads Manager)
    m = manager.mode(root)
    return {"dry_run": m == "read", "mode": m, "route": route, "account_id": account_id}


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
    _overlay_live_status(root, rows)
    counts = {lv: sum(1 for r in rows if r["level"] == lv) for lv in ("campaign", "adset", "ad")}
    keep = {"id", "level", "name"}
    rows = [{k: v for k, v in r.items() if k in keep or v not in (None, 0, 0.0)} for r in rows]   # a missing number is 0
    return {"to": to, "from": frm, "dry_run": cfg["dry_run"], "route": cfg["route"], "banner": BANNER if cfg["dry_run"] else None,
            "poas": poas, "breakeven_roas": api.breakeven(root), "rows": rows, "counts": counts, "days7": days7,
            "controls": controls(root, 20), "refresh": refresh_status(root), "check": last_check(root)}


def _live_status_path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / "live_status.json"


def live_status_data(root: Path) -> dict | None:
    """Return parsed outputs/console/live_status.json when present and valid, else None."""
    p = _live_status_path(root)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict) and any(k in d for k in ("campaigns", "adsets", "ads")):
            return d
    except (OSError, ValueError):
        return None
    return None


def _sync_live_status_after_action(root: Path, t: dict, got: dict | None = None) -> None:
    """Keep outputs/console/live_status.json immediately in sync after a live Meta pause, restart, or budget change."""
    act = str(t.get("action") or "")
    if act not in ("pause", "restart", "budget") or t.get("dry_run"):
        return
    p = _live_status_path(root)
    if not p.exists():
        return
    try:
        ls = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(ls, dict):
            return
    except (OSError, ValueError):
        return
    lvl = str(t.get("level") or "")
    eid = str(t.get("entity_id") or "")
    key_map = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}
    if not eid or lvl not in key_map:
        return
    got = got or {}
    if act == "pause":
        ls["campaigns"] = [r for r in (ls.get("campaigns") or []) if not (lvl == "campaign" and str(r.get("id")) == eid)]
        ls["adsets"] = [
            r for r in (ls.get("adsets") or [])
            if not ((lvl == "adset" and str(r.get("id")) == eid) or (lvl == "campaign" and str(r.get("campaign_id")) == eid))
        ]
        ls["ads"] = [
            r for r in (ls.get("ads") or [])
            if not (
                (lvl == "ad" and str(r.get("id")) == eid)
                or (lvl == "adset" and str(r.get("adset_id")) == eid)
                or (lvl == "campaign" and str(r.get("campaign_id")) == eid)
            )
        ]
    elif act == "restart":
        bucket = key_map[lvl]
        arr = list(ls.get(bucket) or [])
        cur = next((r for r in arr if str(r.get("id")) == eid), None)
        if cur is not None:
            cur["status"] = "ACTIVE"
            cur["effective_status"] = str(got.get("effective_status") or "ACTIVE")
        else:
            arr.append({
                "id": eid, "name": t.get("entity_name") or eid, "status": "ACTIVE",
                "effective_status": str(got.get("effective_status") or "ACTIVE"),
                **({"daily_budget": got.get("daily_budget")} if lvl != "ad" and got.get("daily_budget") is not None else {}),
            })
        ls[bucket] = arr
    elif act == "budget":
        bucket = key_map[lvl]
        val = got.get("daily_budget") if got.get("daily_budget") is not None else t.get("value")
        for r in (ls.get(bucket) or []):
            if str(r.get("id")) == eid and val is not None:
                r["daily_budget"] = float(val)
    ls["as_of"] = datetime.now().astimezone().isoformat(timespec="seconds")
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(ls, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _overlay_live_status(root: Path, rows: list[dict]) -> None:
    """Reconcile raw.meta_* rows against outputs/console/live_status.json, outputs/live/today.json, and newer live controls tickets.

    Crucially, also APPENDS net-new ACTIVE campaigns/adsets/ads present in live_status.json (e.g. launched today)
    that are not yet in raw.meta_* so Atlas AI, Overview, and Ads Manager never miss a same-day launch.
    """
    from core.console import live_today  # noqa: PLC0415
    ls = live_status_data(root)
    today_camps = live_today.fresh_campaigns(root)
    seen: set[tuple[str, str]] = {(str(r.get("level") or ""), str(r.get("id") or "")) for r in rows}
    if ls is not None:
        key_map = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}
        live_by = {
            lvl: {str(x.get("id")): x for x in (ls.get(k) or []) if x.get("id")}
            for lvl, k in key_map.items()
        }
        for r in rows:
            lvl, eid = r.get("level"), str(r.get("id") or "")
            if lvl not in live_by:
                continue
            hit = live_by[lvl].get(eid)
            if hit is not None:
                r["status"] = hit.get("status") or "ACTIVE"
                r["effective"] = hit.get("effective_status") or "ACTIVE"
                if hit.get("name"):
                    r["name"] = str(hit["name"])
                if hit.get("daily_budget") is not None and lvl != "ad":
                    r["budget"] = api._num(hit.get("daily_budget"), 0)  # noqa: SLF001
            elif str(r.get("effective") or r.get("status") or "").upper() == "ACTIVE":
                r["status"] = "PAUSED"
                r["effective"] = "PAUSED"
        # Append net-new live entities (e.g. campaigns/adsets/ads launched today, absent from raw.meta_*)
        for lvl, k in key_map.items():
            for x in ls.get(k) or []:
                eid = str(x.get("id") or "").strip()
                if not eid or (lvl, eid) in seen:
                    continue
                if str(x.get("effective_status") or x.get("status") or "ACTIVE").upper() != "ACTIVE":
                    continue
                parent = (
                    str(x.get("adset_id")) if lvl == "ad" and x.get("adset_id")
                    else str(x.get("campaign_id")) if lvl == "adset" and x.get("campaign_id")
                    else None
                )
                cid = eid if lvl == "campaign" else (str(x.get("campaign_id")) if x.get("campaign_id") else None)
                sp7 = float(x.get("spend_7d") or 0)
                t_row = today_camps.get(eid) if lvl == "campaign" else None
                t_sp = float((t_row or {}).get("spend") or 0)
                t_rev = float((t_row or {}).get("revenue") or (t_row or {}).get("purchase_value") or 0)
                t_pur = float((t_row or {}).get("purchases") or 0)
                sp = sp7 if sp7 > 0 else t_sp
                rows.append({
                    "id": eid,
                    "level": lvl,
                    "name": _s(x.get("name")) or eid,
                    "parent": parent,
                    "campaign_id": cid,
                    "status": _s(x.get("status")) or "ACTIVE",
                    "effective": _s(x.get("effective_status")) or "ACTIVE",
                    "budget": api._num(x.get("daily_budget"), 0) if lvl != "ad" else None,  # noqa: SLF001
                    "y_spend": 0,
                    "spend": api._num(sp, 0),  # noqa: SLF001
                    "purchases": api._num(t_pur, 1) if t_pur else 0,  # noqa: SLF001
                    "revenue": api._num(t_rev, 0) if t_rev else 0,  # noqa: SLF001
                    "roas": api._num(api._div(t_rev, sp)) if t_rev and sp else None,  # noqa: SLF001
                    "poas": None,
                    "last_control": None,
                    "launched_today": True,
                })
                seen.add((lvl, eid))
    # Overlay fresh today campaign spend onto campaign rows (and append net-new same-day campaigns that were paused after spending)
    if today_camps:
        for r in rows:
            if r.get("level") != "campaign":
                continue
            t_row = today_camps.get(str(r.get("id") or ""))
            if not t_row:
                continue
            r["today_spend"] = api._num(t_row.get("spend"), 0)  # noqa: SLF001
            r["today_revenue"] = api._num(t_row.get("revenue") or t_row.get("purchase_value"), 0)  # noqa: SLF001
            r["today_purchases"] = api._num(t_row.get("purchases"), 1)  # noqa: SLF001
            r["today_roas"] = api._num(t_row.get("roas"), 2)  # noqa: SLF001
        for cid, t_row in today_camps.items():
            if ("campaign", cid) in seen:
                continue
            t_sp = float(t_row.get("spend") or 0)
            t_rev = float(t_row.get("revenue") or t_row.get("purchase_value") or 0)
            t_pur = float(t_row.get("purchases") or 0)
            st_val = "PAUSED" if ls is not None else "ACTIVE"
            rows.append({
                "id": cid, "level": "campaign", "name": _s(t_row.get("name")) or cid,
                "parent": None, "campaign_id": cid, "status": st_val, "effective": st_val,
                "budget": None, "y_spend": 0, "spend": api._num(t_sp, 0),  # noqa: SLF001
                "purchases": api._num(t_pur, 1) if t_pur else 0, "revenue": api._num(t_rev, 0) if t_rev else 0,  # noqa: SLF001
                "roas": api._num(api._div(t_rev, t_sp)) if t_rev and t_sp else None,  # noqa: SLF001
                "poas": None, "last_control": None, "launched_today": True,
                "today_spend": api._num(t_sp, 0), "today_revenue": api._num(t_rev, 0),  # noqa: SLF001
                "today_purchases": api._num(t_pur, 1), "today_roas": api._num(t_row.get("roas"), 2),  # noqa: SLF001
            })
            seen.add(("campaign", cid))
    # Also apply any verified live control ticket finished after live_status.json["as_of"]
    as_of = str((ls or {}).get("as_of") or "")[:19]
    paused_camps: set[str] = set()
    paused_sets: set[str] = set()
    latest_done: dict[tuple[str, str], dict] = {}
    for c in controls(root, 200)[::-1]:
        if c.get("status") != "done" or c.get("dry_run"):
            continue
        fin = str(c.get("finished") or c.get("at") or "")[:19]
        if as_of and fin and fin <= as_of:
            continue
        lvl, eid = str(c.get("level") or ""), str(c.get("entity_id") or "")
        if lvl and eid:
            latest_done[(lvl, eid)] = c
    for (lvl, eid), c in latest_done.items():
        if c.get("action") == "pause":
            if lvl == "campaign":
                paused_camps.add(eid)
            elif lvl == "adset":
                paused_sets.add(eid)
    if latest_done:
        for r in rows:
            lvl, eid = str(r.get("level") or ""), str(r.get("id") or "")
            c = latest_done.get((lvl, eid))
            if c:
                if c.get("action") == "pause":
                    r["status"], r["effective"] = "PAUSED", "PAUSED"
                elif c.get("action") == "restart":
                    r["status"], r["effective"] = "ACTIVE", "ACTIVE"
                elif c.get("action") == "budget" and c.get("value") is not None:
                    r["budget"] = api._num(c.get("value"), 0)  # noqa: SLF001
            elif lvl == "adset" and str(r.get("campaign_id") or "") in paused_camps:
                r["effective"] = "CAMPAIGN_PAUSED"
            elif lvl == "ad" and (str(r.get("campaign_id") or "") in paused_camps or str(r.get("parent") or "") in paused_sets):
                r["effective"] = "CAMPAIGN_PAUSED"


# ------------------------------------------------------------------ the owner's change

def _entity(root: Path, level: str, entity_id: str) -> dict:
    tbl, idc, namec = {"campaign": ("meta_campaigns", "campaign_id", "campaign_name"),
                       "adset": ("meta_adsets", "adset_id", "adset_name"), "ad": ("meta_ads", "ad_id", "ad_name")}[level]
    bud = "try_cast(daily_budget AS DOUBLE)" if level != "ad" else "NULL"
    con = api._ro(root)  # noqa: SLF001
    try:
        r = con.execute(f"SELECT {namec}, status, effective_status, {bud} FROM raw.{tbl} WHERE {idc} = ?", [entity_id]).fetchone()  # noqa: S608
    finally:
        con.close()
    ls = live_status_data(root)
    ls_bucket = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}[level]
    ls_hit = next((x for x in ((ls or {}).get(ls_bucket) or []) if str(x.get("id")) == str(entity_id)), None)
    if r:
        ent = {"name": r[0] or entity_id, "status": r[1], "effective": r[2], "budget": float(r[3]) if r[3] else None}
        if ls_hit:
            ent["name"] = ls_hit.get("name") or ent["name"]
            ent["status"] = ls_hit.get("status") or "ACTIVE"
            ent["effective"] = ls_hit.get("effective_status") or "ACTIVE"
            if level != "ad" and ls_hit.get("daily_budget") is not None:
                ent["budget"] = float(ls_hit["daily_budget"])
        return ent
    if ls_hit:
        return {
            "name": ls_hit.get("name") or entity_id,
            "status": ls_hit.get("status") or "ACTIVE",
            "effective": ls_hit.get("effective_status") or "ACTIVE",
            "budget": float(ls_hit["daily_budget"]) if level != "ad" and ls_hit.get("daily_budget") is not None else None,
        }
    if level == "campaign":
        from core.console import live_today  # noqa: PLC0415
        t_hit = live_today.fresh_campaigns(root).get(str(entity_id))
        if t_hit:
            st_val = "PAUSED" if ls is not None else "ACTIVE"
            return {"name": t_hit.get("name") or entity_id, "status": st_val, "effective": st_val, "budget": None}
    raise ValueError(f"no {level} {entity_id} in the warehouse")


def fmt_money(v) -> str:
    return f"{float(v):,.0f}"


PLACEMENT = __import__("re").compile(r"^(facebook|instagram|audience_network|messenger|threads):(\*|[a-z_]{2,40})$")


def _drop_list(body: dict) -> list[str]:
    drop = body.get("exclude") or body.get("placements") or []
    if isinstance(drop, str):
        drop = [x.strip() for x in drop.split(",") if x.strip()]
    if not drop or not all(isinstance(x, str) and PLACEMENT.match(x) for x in drop):
        raise ValueError("exclude: placements like audience_network:* (a whole platform) or facebook:right_hand_column")
    return sorted(set(drop))


def _placements_fanout(root: Path, body: dict, by: str, executor=None) -> dict:
    """Remove placements across every live ad set of a campaign, or of the whole account: one ticket per ad set."""
    drop = _drop_list(body)
    lv = str(body.get("level", ""))
    con = api._ro(root)  # noqa: SLF001
    try:
        sql = "SELECT adset_id FROM raw.meta_adsets WHERE upper(status) = 'ACTIVE'"
        args: list = []
        if lv == "campaign":
            cid = str(body.get("entity_id") or "")
            if not cid.isdigit():
                raise ValueError("give the campaign's numeric entity_id")
            sql += " AND campaign_id = ?"
            args.append(cid)
        ids = [str(r[0]) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()
    if not ids:
        raise ValueError("no live ad sets there")
    if len(ids) > 60:
        raise ValueError(f"{len(ids)} live ad sets: pick a campaign, or change at most 60 at once")
    tickets = [create(root, {"level": "adset", "entity_id": i, "action": "placements", "exclude": drop,
                             "why": body.get("why") or f"Remove {', '.join(drop)} across {'the account' if lv == 'account' else 'the campaign'}"},
                      by, executor) for i in ids]
    return {"ticket_id": None, "status": "fanned_out", "tickets": tickets, "count": len(tickets),
            "result": f"{len(tickets)} ad sets: one change each, run one after another"}


def _seven(root: Path, level: str, entity_id: str) -> dict:
    d = ads(root)
    r = next((x for x in d["rows"] if x["level"] == level and x["id"] == entity_id), None) or {}
    return {k: r.get(k) for k in ("y_spend", "spend", "purchases", "revenue", "roas", "poas")} | {"from": d["from"], "to": d["to"]}


@trace.traced("button:owner_control", inputs=lambda root, body, by="owner", *a, **k: {k2: (body or {}).get(k2) for k2 in ("level", "entity_id", "action")} | {"by": by})
def create(root: Path, body: dict, by: str = "owner", executor=None) -> dict:
    """The owner pressed Pause or Turn on: write the ticket, approve it (the owner pressed it), run the executor."""
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    root = Path(root)
    action = ACTIONS.get(str(body.get("action", "")))
    if action == "placements" and str(body.get("level", "")) in ("account", "campaign") or \
            (action == "placements" and LEVELS.get(str(body.get("level", ""))) == "campaign"):
        return _placements_fanout(root, body, by, executor)
    level = LEVELS.get(str(body.get("level", "")))
    eid = str(body.get("entity_id") or "").strip()
    if not level or not action or not eid.isdigit():
        raise ValueError("give level (campaign, adset, ad), a numeric entity_id and an action: pause, restart, budget, placements or launch")
    ent = _entity(root, level, eid)
    if str(ent["status"]).upper() in ("ARCHIVED", "DELETED"):
        raise ValueError(f"{ent['name']} is {str(ent['status']).lower()}: it cannot be changed")
    extra: dict = {}
    cfg0 = config(root)
    if cfg0.get("mode") == "draft" and action in ("pause", "restart"):
        raise ValueError("Draft permission: pausing or turning on changes live delivery at once, so it needs Publish "
                         "(Ads Manager, top right). Budget, placement and new-ad changes are staged as drafts.")
    if action == "pause" and str(ent["status"]).upper() == "PAUSED":
        raise ValueError(f"{ent['name']} is already paused")
    if action == "restart" and str(ent["status"]).upper() == "ACTIVE":
        raise ValueError(f"{ent['name']} is already on")
    if action == "budget":
        if level == "ad":
            raise ValueError("budgets are set on a campaign or an ad set")
        try:
            new = round(float(str(body.get("value", "")).replace(",", "")), 2)
        except ValueError:
            raise ValueError("value: the new daily budget as a number, for example 15000") from None
        cur = ent.get("budget")
        if not cur:
            raise ValueError(f"{ent['name']} has no daily budget of its own (it may use a lifetime budget or its campaign's)")
        if new <= 0 or new > cur * MAX_BUDGET_STEP or new < cur / MAX_BUDGET_STEP:
            raise ValueError(f"{fmt_money(new)} is more than {MAX_BUDGET_STEP:g}x away from today's {fmt_money(cur)}; "
                             "make the change in steps, or in Ads Manager")
        if abs(new - cur) < 1:
            raise ValueError(f"{ent['name']} already has a daily budget of {fmt_money(cur)}")
        extra = {"value": new, "budget_before": cur, "proposed_daily_budget": new}
    if action == "placements":
        if level != "adset":
            raise ValueError("placements are changed on an ad set (or pick a campaign or the account to change every live ad set)")
        drop = _drop_list(body)
        extra = {"placements": drop}
    if action == "launch":
        if level != "ad":
            raise ValueError("launch copies one ad: pick an ad")
    tid = f"OC-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    if cfg0.get("mode") == "publish":
        expected = {"pause": "Spend should stop on this item.", "restart": "Delivery should resume.",
                    "budget": "Daily spend should move toward the new budget.",
                    "placements": "Delivery should stop in the removed placements.",
                    "launch": "The copy should begin delivery."}
        break_even = api.breakeven(root)
        extra["review"] = {"expected": expected[action], "profit_rollback_roas": break_even if break_even and action != "pause" else None}
    t = {"ticket_id": tid, "at": datetime.now().isoformat(timespec="seconds"), "by": by, "source": "owner_control",
         "action": action, "level": level, "entity_id": eid, "entity_name": ent["name"],
         "status_before": ent["status"], "effective_before": ent["effective"], "why": str(body.get("why") or "")[:300],
         "seven_day": _seven(root, level, eid), "mode": cfg0.get("mode", "publish"), **extra}
    con = api._rw(root)  # noqa: SLF001
    try:
        blocked = money_gate(con, root, t, cfg0)
        if blocked:   # a hard money rule stops the press: logged and shown, never approved or sent
            t.update(status="blocked", result=f"not made: {blocked}")
            append_event(con, ticket_id=tid, event_type="blocked", actor="validators.py",
                         payload={"source": "owner_control", "action": action, "entity_id": eid,
                                  "entity_name": ent["name"], "why": blocked, **extra})
        else:
            append_event(con, ticket_id=tid, event_type="approved", actor=by,
                         payload={"why": t["why"] or f"Owner chose to {VERB[action]} it on the Ads screen",
                                  "channel": "console", "source": "owner_control", "action": action, "level": level,
                                  "entity_id": eid, "entity_name": ent["name"], **extra})
            try:
                t.update(execute(con, root, t, executor=executor))
            except Exception as e:  # noqa: BLE001  (the ticket is kept, marked failed, never retried blindly)
                t.update(status="failed", result=f"not made: {type(e).__name__}: {str(e)[:200]}")
            append_event(con, ticket_id=tid, event_type="note", actor="owner_control",
                         payload={"kind": "owner_control", "status": t["status"], "result": t["result"],
                                  "action": action, "entity_name": ent["name"], "calls": len(t.get("calls") or [])})
    finally:
        con.close()
    if blocked:
        _append(root, t)
        raise ValueError(f"Not made: {blocked}")
    _append(root, t)
    if t.get("status") == "running":
        th = threading.Thread(target=_finish_live, args=(root, dict(t)), daemon=True)
        RUNNING[tid] = th
        th.start()
    return t


def _signal(root: Path) -> str | None:
    p = Path(root) / "outputs" / "signal-qa" / "signal.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("status") if p.exists() else None
    except (OSError, ValueError):
        return None


def money_gate(con, root: Path, t: dict, cfg: dict | None = None) -> str | None:
    """The money rules of validators.py on an owner's (or Atlas AI's, or a schedule's) change, before anything is
    approved or sent: R3 the account's daily spend cap, R4 at most +20% in 48 hours (raises already made or on their way
    count), R6 tracking must pass before a raise or a launch, R23 sale-only winners, and the budget numbers checked
    against the brand's data. Returns the plain reason when a rule blocks, else None.

    Only changes that add spend are checked. A budget cut, a pause and a placement change lower spend; turning
    something back on has no rule in validators.py. There is no owner override for a blocked rule: the owner changes
    the rule's setting (the Brand Brain guardrails) or makes the change in smaller steps."""
    from core.act import deploy, spend_facts  # noqa: PLC0415
    from core.engine.workspace import Workspace  # noqa: PLC0415
    vt = {"ticket_id": t["ticket_id"], "level": t["level"], "entity_id": t["entity_id"], "entity_name": t["entity_name"]}
    facts = None
    if t["action"] == "budget":
        if float(t["value"]) <= float(t["budget_before"]):
            return None
        vt.update(action="scale", current_daily_budget=t["budget_before"], proposed_daily_budget=t["value"])
        facts = spend_facts.recompute(root, vt, con=con, current=t["budget_before"])
    elif t["action"] == "launch":
        vt.update(action="launch", adds_spend=True)
    else:
        return None
    try:
        brain = Workspace(root).brain()
    except Exception:  # noqa: BLE001
        brain = {}
    checks = deploy._validators().run_spend(vt, brain, signal_status=_signal(root), facts=facts,  # noqa: SLF001
                                            for_write=not (cfg or {}).get("dry_run", True), brand_root=root,
                                            today=datetime.now().date().isoformat())
    blocks = [c.reason for c in checks if c.status == "BLOCK"]
    return "; ".join(blocks) if blocks else None


def execute(con, root: Path, t: dict, cfg: dict | None = None, executor=None) -> dict:
    """The one executor for owner changes. It never calls Meta itself: dry run writes the plan, the connector route
    queues the call for a Claude session with the Meta connector, and the token route is not wired yet (TODO)."""
    from core.act import deploy, refresh  # noqa: PLC0415
    cfg = cfg or config(root)
    verb = VERB[t["action"]]
    try:
        live = refresh.live_entity(con, t["level"], t["entity_id"]) or {}
    except Exception:  # noqa: BLE001
        live = {}
    if not live or (t.get("action") == "budget" and live.get("daily_budget") is None):
        ls = live_status_data(root)
        ls_bucket = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}.get(t["level"], "")
        ls_hit = next((x for x in ((ls or {}).get(ls_bucket) or []) if str(x.get("id")) == str(t["entity_id"])), None)
        if ls_hit:
            live.setdefault("status", ls_hit.get("status") or "ACTIVE")
            if t["level"] != "ad" and ls_hit.get("daily_budget") is not None:
                live["daily_budget"] = float(ls_hit["daily_budget"])
        if not live.get("status") and t.get("status_before"):
            live["status"] = t["status_before"]
        if live.get("daily_budget") is None and t.get("budget_before") is not None:
            live["daily_budget"] = float(t["budget_before"])
    plan = deploy.build({**t, "level": t["level"]}, live, cfg["account_id"])
    prepared = {"status": "ready", "plan": asdict(plan)}
    calls = [{"tool": c["tool"], "args": {k: v for k, v in c["args"].items()}} for c in plan.mcp]
    if cfg["dry_run"]:
        r = deploy.execute(con, root, prepared, dry_run=True, actor=t.get("by", "owner"), entity_name=t["entity_name"])
        if not r.get("dry_run"):
            return {"status": "failed", "dry_run": True, "route": cfg["route"], "calls": calls, "result": f"not recorded: {r.get('why')}"}
        say = {"budget": lambda: f" to {fmt_money(t['value'])} a day (now {fmt_money(t['budget_before'])})",
               "placements": lambda: f": remove {', '.join(t['placements'])}"}.get(t["action"], lambda: "")()
        return {"status": "dry_run", "dry_run": True, "route": cfg["route"], "calls": calls,
                "result": f"dry run: would {verb} {t['entity_name']}{say}"}
    if cfg["route"] == "mcp":
        r = deploy.execute(con, root, prepared, dry_run=False, executor=None, actor=t.get("by", "owner"),
                           entity_name=t["entity_name"])
        if not r.get("queued"):
            return {"status": "failed", "dry_run": False, "route": "mcp", "calls": calls, "result": f"not queued: {r.get('why')}"}
        c = calls[0] if calls else {}
        from core.act import mcp_runner  # noqa: PLC0415
        if mcp_runner.find_claude():         # a click starts Claude now (background thread, see _finish_live)
            return {"status": "running", "dry_run": False, "route": "mcp", "calls": calls,
                    "result": f"running: Claude is about to {verb} {t['entity_name']} in Meta"}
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
    """The Refresh button's state: this process's run, or a pull another process (the worker, a second window) holds,
    plus how old the data is (`minutes_since_last`) and whether the app should pull now that it opened (`on_open_due`)."""
    from core.act import mcp_runner  # noqa: PLC0415
    from core.alwayson import autosync  # noqa: PLC0415
    root = Path(root)
    s = None
    p = root / "outputs" / "sync" / "last_sync.json"
    try:
        s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        s = None
    cfg = config(root)
    mcp = cfg["route"] == "mcp"
    live = mcp and bool(mcp_runner.find_claude())
    out = {**REFRESH}
    other = autosync.running(root) if REFRESH.get("state") != "running" else None
    if other:     # a pull started elsewhere (the always-on worker, the app opening in another window)
        out.update(state="running", message=other.get("message") or "Pulling today's numbers…", stage=other.get("stage"),
                   mode=other.get("mode"), started=other.get("started"), brand=root.name)
    try:
        age = autosync.minutes_since_last(root)
    except Exception:  # noqa: BLE001
        age = None
    last = [x for x in ((s or {}).get("finished"), REFRESH.get("finished") if REFRESH.get("brand") == root.name else None) if x]
    return {**out, "last_refreshed": max(last) if last else None, "last_mode": (s or {}).get("mode"),
            "minutes_since_last": None if age is None else round(age, 1),
            "on_open_due": bool(live and autosync.on_open_due(root)),
            "pulls_meta": live or not mcp,
            "note": ("Starts Claude on this computer, which reads today's numbers and yesterday's (until it is final) "
                     "from your Meta connector (read only, nothing is changed), with the store's orders for the same "
                     "days, and writes them over the old ones in the warehouse. About a minute." if live else
                     "Meta numbers come in through the Meta connector in the nightly Claude run (the claude app is not "
                     "on this computer). This button rebuilds the warehouse from the files already here.") if mcp else
                    "This button pulls today and yesterday from Meta (read only) and updates the warehouse."}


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


CORE_DAILY_ITEMS = frozenset({
    "account_daily",
    "campaign_daily",
    "adset_daily",
    "ad_daily",
    "placement_daily",
    "live_status",
})


def refresh(root: Path, local: bool = False, runner=None, wait: bool = False, core_only: bool = False,
            resync: bool = False) -> dict:
    """Refresh data. Route mcp with the claude CLI here: a headless Claude makes the sync plan's read-only Meta calls,
    Python saves each result as returned (meta/incoming/) and runs the incremental sync. Without the CLI, or with
    local=True ("Rebuild from files"), only the local rebuild runs. If core_only=True, pulls only the core daily
    account/campaign/adset/ad/placement/live_status items (skipping heavy media catalog batches) for fast T-1
    reconciliation. If the pull fails, the local rebuild runs anyway.

    A pull (route mcp with the claude app, or the read-only token) now goes through the one hands-free engine,
    core/alwayson/autosync.py: today and yesterday (until it is final) only, written over in place; core_only is the
    same pull. resync=True is the owner's "Resync catalog & creatives". local=True keeps the rebuild from files."""
    from core.act import mcp_runner  # noqa: PLC0415
    root = Path(root)
    if REFRESH["state"] == "running":
        return refresh_status(root)
    route = config(root)["route"]
    run = runner or mcp_runner
    pull = not local and route == "mcp" and bool(run.find_claude())
    local_only = local or (route == "mcp" and not pull)
    if not local and (pull or route in ("api", "token")):
        return _refresh_engine(root, runner, wait, "resync" if resync else "quick")

    def step(msg: str, stage: str) -> None:
        REFRESH.update(message=msg, stage=stage)

    @trace.traced("button:refresh_data", root=root, inputs={"pull": pull, "local": local_only, "core_only": core_only})
    def job():
        from core.connect.sync import sync  # noqa: PLC0415
        with api._build_lock:  # noqa: SLF001
            REFRESH.update(state="running", brand=root.name, started=datetime.now().isoformat(timespec="seconds"), finished=None, stage="started",
                           mode="reconcile" if (pull and core_only) else ("meta pull" if pull else "local rebuild" if local_only else "sync"), pull=None)
            before = _max_dates(root)
            note = ""
            try:
                fell_back = False
                if pull:
                    step("Planning what to read from Meta…", "plan")
                    sync(root, plan_only=True)                                  # = python -m core.pack sync <brand> --plan
                    plan = json.loads((root / "outputs" / "sync" / "meta_mcp_plan.json").read_text(encoding="utf-8"))
                    items = [i for i in plan["items"] if not i.get("backfill")]   # a month backfill is too big for one session
                    if core_only:
                        core_items = [i for i in items if str(i.get("item") or "") in CORE_DAILY_ITEMS]
                        if core_items:
                            items = core_items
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
                step("Loading store orders, COGS & rebuilding warehouse…", "loading")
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
            try:
                from core.console import bundle as _bundle, insights as _insights  # noqa: PLC0415
                _insights.clear_cache()
                _bundle.invalidate_all_caches()
            except Exception:  # noqa: BLE001
                pass
            _log_refresh(root)
            trace.current().outcome("failed" if REFRESH.get("state") == "failed" else "done", REFRESH.get("message"),
                                    pull=REFRESH.get("pull"), result=REFRESH.get("result"))

    REFRESH.update(state="running", message="Starting…", stage="started", result=None, pull=None)
    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return refresh_status(root)


def _refresh_engine(root: Path, runner, wait: bool, mode: str) -> dict:
    """The button's pull through core/alwayson/autosync.run (the same engine the worker and the app's open use)."""
    from core.alwayson import autosync  # noqa: PLC0415
    root = Path(root)
    other = autosync.running(root)
    if other:
        return refresh_status(root)

    def step(msg: str, stage: str | None = None) -> None:
        REFRESH.update(message=msg, stage=stage or REFRESH.get("stage"))

    @trace.traced(f"button:refresh_data:{mode}", root=root, inputs={"mode": mode})
    def job():
        REFRESH.update(state="running", brand=root.name, started=datetime.now().isoformat(timespec="seconds"), finished=None,
                       stage="started", mode="resync" if mode == "resync" else "today + yesterday", pull=None, result=None)
        try:
            r = autosync.run(root, mode, progress=step, runner=runner)
            ms = r.get("meta_store") or {}
            REFRESH.update(state={"done": "done", "busy": "done"}.get(ms.get("state"), "failed"), stage="done",
                           message=ms.get("message") or "", pull=r.get("pull"),
                           result={"seconds": r.get("seconds"), "timings": r.get("timings"), "yesterday": r.get("yesterday"),
                                   "settled": (r.get("settle") or {}).get("settled"), "fold": r.get("fold")})
        except BaseException as e:  # noqa: BLE001
            REFRESH.update(state="failed", stage="done", message=f"{type(e).__name__}: {str(e)[:200]}")
        REFRESH["finished"] = datetime.now().isoformat(timespec="seconds")
        trace.current().outcome("failed" if REFRESH.get("state") == "failed" else "done", REFRESH.get("message"),
                                pull=REFRESH.get("pull"), result=REFRESH.get("result"))

    REFRESH.update(state="running", message="Starting…", stage="started", result=None, pull=None, brand=root.name)
    th = threading.Thread(target=job, daemon=True, name=f"refresh-{mode}-{root.name}")
    th.start()
    if wait:
        th.join()
    return refresh_status(root)


def resync(root: Path, runner=None, wait: bool = False) -> dict:
    """The owner's "Resync catalog & creatives": the catalogue, every creative and media file not held yet, the
    breakdowns and the change log (read only), then the full build."""
    return refresh(root, runner=runner, wait=wait, resync=True)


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
class _Stop(Exception):
    """A step failed: the change stops there and the ticket says which step."""


def _finish_live(root: Path, t: dict, runner=None) -> dict:
    with _LIVE:
        return _finish_live_one(root, t, runner)


def _finish_live_one(root: Path, t: dict, runner=None) -> dict:
    """Run the owner's change through `claude -p` (one allowed connector tool per call), step by step, then read the
    entity back from Meta and record the receipt. Never raises.
      pause       ads_update_entity status PAUSED (live at once, even in Meta's draft mode)
      restart     ads_activate_entity
      budget      ads_update_entity daily_budget; if Meta staged it as a draft edit, ads_activate_entity publishes it
                  as it is (publish_as_active false, so the status never changes)
      placements  read the ad set's live targeting, remove the placements (every other key unchanged, checked), write
                  it, publish the staged edit the same way
      launch      ads_duplicate_entity (one copy of the ad, paused), then ads_activate_entity on the copy"""
    from core.act import deploy, mcp_runner  # noqa: PLC0415
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    run = runner or mcp_runner
    root = Path(root)
    tid, name, act = t["ticket_id"], t["entity_name"], t["action"]
    steps: list = []
    model = mcp_runner.model_for(root)

    def call(tool: str, args: dict) -> dict:
        r = run.run_call(tool, args, cwd=root, model=model)
        steps.append({k: r.get(k) for k in ("ok", "tool", "error", "seconds", "cost_usd")} | {"response": str(r.get("response"))[:2000]})
        if not r.get("ok"):
            raise _Stop(f"{tool} failed: {r.get('error')}")
        return r

    draft_only = t.get("mode") == "draft"
    notes: list = []

    def publish_if_staged(r: dict, base: dict) -> None:
        staged = mcp_runner.find_key(r.get("response"), "is_draft") is True
        if draft_only:   # draft permission: leave it in Meta's draft for a person to publish
            notes.append("staged in Meta's draft: publish it in Ads Manager" if staged
                         else "Meta applied it at once (this ad account has no draft mode)")
            return
        if staged:
            call("ads_activate_entity", {**base, "publish_as_active": False})

    shows, live = None, {}
    try:
        first = (t.get("calls") or [None])[0]
        if not first:
            raise ValueError("no call in the plan")
        acct = str(first["args"]["ad_account_id"])
        et = deploy.ENTITY[t["level"]]
        base = {"ad_account_id": acct, "entity_id": t["entity_id"], "entity_type": et}
        target, extra, check = t["entity_id"], (), {}
        if act == "pause":
            call("ads_update_entity", {**base, "fields": json.dumps({"status": "PAUSED"})})
            check = {"status": "PAUSED"}
        elif act == "restart":
            call("ads_activate_entity", dict(base))
            check = {"status": "ACTIVE"}
        elif act == "budget":
            r = call("ads_update_entity", {**base, "fields": json.dumps({"daily_budget": deploy.minor(t["value"])})})
            publish_if_staged(r, base)
            extra, check = ("daily_budget",), {"daily_budget": float(t["value"])}
        elif act == "placements":
            rb0 = run.read_status(acct, t["level"], t["entity_id"], extra=("targeting",), cwd=root, model=model)
            now = mcp_runner.as_json((rb0.get("live") or {}).get("targeting"))
            if not rb0.get("ok") or not isinstance(now, dict):
                raise _Stop("could not read the ad set's live targeting from Meta, so nothing was changed")
            tgt = deploy.exclude_placements(now, t["placements"])
            changed = {k for k in set(now) | set(tgt) if now.get(k) != tgt.get(k)}
            if not changed <= deploy.PLACEMENT_KEYS:
                raise _Stop(f"refused: the new targeting would also change {sorted(changed - deploy.PLACEMENT_KEYS)}")
            if not changed:
                raise _Stop("those placements are already off for this ad set")
            t["targeting_before"] = now
            r = call("ads_update_entity", {**base, "fields": json.dumps({"targeting": tgt})})
            publish_if_staged(r, base)
            extra, check = ("targeting",), {"publisher_platforms": tgt["publisher_platforms"]}
        elif act == "launch":
            r = call("ads_duplicate_entity", {"ad_account_id": acct, "entity_type": "ad", "copy_requests": [{"entity_id": t["entity_id"]}]})
            new = mcp_runner.copy_id(r.get("response"), t["entity_id"])
            if not new:
                raise _Stop("Meta made the copy but its id was not in the reply, so it was not switched on; see Ads Manager")
            t["new_ad_id"] = new
            if draft_only:   # draft permission: the copy stays paused (or staged) for a person to switch on
                notes.append("the copy is paused, not switched on")
                target, check = new, {}
            else:
                call("ads_activate_entity", {"ad_account_id": acct, "entity_id": new, "entity_type": "ad", "publish_as_active": True})
                target, check = new, {"status": "ACTIVE"}
        else:
            raise ValueError(f"no live steps for {act}")
        if draft_only:
            check = {}   # nothing is live yet, so there is nothing to compare; the read-back still records Meta's state
        rb = run.read_status(acct, t["level"], target, extra=extra, cwd=root, model=model)
        live = rb.get("live") or {}
        shows = live.get("effective_status") or live.get("status")
        raw = {k: v for k, v in live.items() if k != "targeting"}
        if isinstance(raw.get("daily_budget"), dict):   # the connector may answer {"value": "7500", "unit": "INR"}: whole rupees
            raw["daily_budget"], raw["_minor_units"] = raw["daily_budget"].get("value"), False
        got = deploy.normalise_live(raw)
        if "publisher_platforms" in check:
            got["publisher_platforms"] = (mcp_runner.as_json(live.get("targeting")) or {}).get("publisher_platforms") \
                if isinstance(mcp_runner.as_json(live.get("targeting")), dict) else None
        bad = deploy.mismatches(check, got) if rb.get("ok") else ["not read back"]
        receipt = {"steps": steps, "readback": {k: rb.get(k) for k in ("ok", "live", "error", "seconds")}}
        con = api._rw(root)  # noqa: SLF001
        try:
            deploy.record_receipt(con, root, tid, receipt, {k: got.get(k) for k in ("status", "effective_status", "daily_budget")})
            what = {"budget": lambda: f" to {fmt_money(t.get('value'))} a day",
                    "placements": lambda: f": removed {', '.join(t.get('placements') or [])}",
                    "launch": lambda: f" (new ad {t.get('new_ad_id')})"}.get(act, lambda: "")()
            what += f" ({'; '.join(notes)})" if notes else ""
            if not bad:
                t.update(status="done", result=f"{DONE[act]} {name}{what} in Meta (checked{': ' + shows if shows else ''})")
            elif rb.get("ok"):
                t.update(status="done", result=f"{DONE[act]} {name}{what} in Meta, but the check shows {'; '.join(bad)}")
            else:
                t.update(status="done", result=f"{DONE[act]} {name}{what} in Meta (not checked: {rb.get('error')})")
            t["receipt"] = receipt
            _sync_live_status_after_action(root, t, got)
            append_event(con, ticket_id=tid, event_type="note", actor="owner_control",
                         payload={"kind": "owner_control", "status": t["status"], "result": t["result"], "action": act,
                                  "entity_name": name, "calls": len(steps), "readback": live})
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001  (_Stop or anything else: off the queue, so no later run repeats it unasked)
        q = root / "outputs" / "act" / "mcp_queue.json"
        try:
            if q.exists():
                items = json.loads(q.read_text(encoding="utf-8"))
                q.write_text(json.dumps([i for i in items if i.get("ticket_id") != tid], indent=2), encoding="utf-8")
        except (OSError, ValueError):
            pass
        done_steps = [x["tool"] for x in steps if x.get("ok")]
        if steps and not shows:   # a Meta call ran: say what Meta shows now, so the owner knows where it stands
            try:
                acct0 = str(((t.get("calls") or [{}])[0].get("args") or {}).get("ad_account_id") or "")
                rbf = run.read_status(acct0, t["level"], t.get("new_ad_id") or t["entity_id"], cwd=root, model=model) if acct0 else {}
                lv = rbf.get("live") or {}
                shows = lv.get("effective_status") or lv.get("status")
            except Exception:  # noqa: BLE001
                shows = None
        t.update(status="failed", result=f"not made: {str(e)[:300]}" + (f" (done before it stopped: {', '.join(done_steps)})" if done_steps else "")
                 + (f" (Meta shows {shows})" if shows else ""), receipt={"steps": steps})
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
