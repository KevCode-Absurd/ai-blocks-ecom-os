"""Today so far: today's numbers for the screens, kept in the warehouse (main.live_today), never in the day tables.

The day tables (meta_daily_insights, the landing files) keep whole days only, so rules and learning never see half a
day. Today's numbers live apart, in two small warehouse tables overwritten by every pull:

    main.live_today       one row per level: the account, each campaign and each ad (Meta, so far today; an ad's
                          campaign in parent_id) and the store
    main.live_today_info  one row: when, from where, the store's note, what the pull cost

They are written by the hands-free pull (core/alwayson/autosync.py quick: ONE read-only Meta run brings yesterday's
and today's day rows; today's are split off here) or, with a read-only Meta token (META_ACCESS_TOKEN), by one Graph
API GET (core/connect/meta_pull.py: GET only, a token with write scopes is refused). The screens read them through
snapshot(), so every number on screen comes from the database. outputs/live/today.json is no longer written; it is
read only for a brand whose warehouse has no live_today table yet.

    GET  /api/today/live   -> the last snapshot (stale when it is from an earlier day) and the refresh state
    POST /api/today/live   -> start a refresh (editor and up); poll GET until state is no longer "running"
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
import traceback
from datetime import date, datetime
from pathlib import Path

STATE: dict = {"state": "idle", "message": None, "started": None, "finished": None}
_STATES: dict[str, dict] = {}
_lock = threading.RLock()  # refresh() holds it while calling snapshot() -> brand_state()


def _brand_key(root: Path) -> str:
    return str(Path(root).resolve())


def brand_state(root: Path) -> dict:
    """Per-brand live refresh state so a sync on one brand never leaks into another brand's tab."""
    k = _brand_key(root)
    with _lock:
        st = _STATES.get(k)
        if st is None:
            st = {"state": "idle", "message": None, "started": None, "finished": None}
            _STATES[k] = st
        return dict(st)


def _set_state(root: Path, **updates) -> None:
    k = _brand_key(root)
    with _lock:
        st = _STATES.setdefault(k, {"state": "idle", "message": None, "started": None, "finished": None})
        st.update(updates)
        STATE.update(st)


def _path(root: Path) -> Path:
    return Path(root) / "outputs" / "live" / "today.json"


# ------------------------------------------------------------------ the warehouse tables

LIVE_DDL = (
    """CREATE TABLE IF NOT EXISTS main.live_today (
        date DATE, as_of TIMESTAMP, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR, objective VARCHAR,
        spend DOUBLE, revenue DOUBLE, purchases DOUBLE, impressions DOUBLE, reach DOUBLE, link_clicks DOUBLE,
        landing_page_views DOUBLE, add_to_cart DOUBLE, orders DOUBLE, source VARCHAR, parent_id VARCHAR)""",
    "ALTER TABLE main.live_today ADD COLUMN IF NOT EXISTS parent_id VARCHAR",
    """CREATE TABLE IF NOT EXISTS main.live_today_info (
        date DATE, as_of TIMESTAMP, meta_as_of TIMESTAMP, store_as_of TIMESTAMP, meta_source VARCHAR,
        store_note VARCHAR, cost_usd DOUBLE, seconds DOUBLE, live_status VARCHAR)""",
)
_LIVE_COLS = ("spend", "revenue", "purchases", "impressions", "reach", "link_clicks", "landing_page_views", "add_to_cart",
              "orders")
_SNAP_CACHE: dict[str, tuple] = {}


def _db(root: Path) -> Path:
    return Path(root) / "warehouse.duckdb"


def _write_retry(root: Path, fn, tries: int = 40, wait: float = 0.5):
    """Run fn(con) on a read-write warehouse connection. The console (another process) may hold the file for a read
    for a moment: wait and try again rather than lose today's numbers."""
    from core.memory.warehouse import connect
    last = None
    for _ in range(tries):
        try:
            try:   # this thread's own read anchors would block the write (core/console/api.py _rw)
                from core.console import api as _api
                if getattr(_api._REQ, "anchors", None):
                    _api._release(str(_db(root).resolve()))
            except Exception:
                pass
            con = connect(_db(root))
        except Exception as e:
            last = e
            time.sleep(wait)
            continue
        try:
            for ddl in LIVE_DDL:
                con.execute(ddl)
            return fn(con)
        finally:
            con.close()
    raise RuntimeError(f"the warehouse stayed locked: {last}")


def save(root: Path, day: date, *, meta: dict | None = None, campaigns: list[dict] | None = None,
         ads: list[dict] | None = None, store: dict | None = None, store_note: str | None = None, store_done: bool = False, meta_source: str | None = None,
         cost_usd=None, seconds=None, live_status: dict | None = None) -> None:
    """Overwrite today's rows in the warehouse. Meta (meta given) and the store (store_done) are replaced on their own,
    so the Meta numbers show while the store is still being read. Rows of an earlier day are dropped."""
    now = datetime.now().replace(microsecond=0)
    d = day.isoformat()

    def row(level, eid, name, objective, m, source, parent=None):
        return [d, now, level, eid, name, objective, *[None if m.get(k) is None else float(m.get(k) or 0) for k in _LIVE_COLS],
                source, parent]

    rows = []
    if meta is not None:
        m = dict(meta)
        m.setdefault("revenue", m.get("purchase_value"))
        rows.append(row("account", "account", "Account", None, m, meta_source))
        for c in campaigns or []:
            cm = {**c, "revenue": c.get("purchase_value") if c.get("purchase_value") is not None else c.get("revenue")}
            rows.append(row("campaign", str(c.get("id")), c.get("name"), c.get("objective"), cm, meta_source))
        for a in ads or []:
            am = {**a, "revenue": a.get("purchase_value") if a.get("purchase_value") is not None else a.get("revenue")}
            rows.append(row("ad", str(a.get("id")), a.get("name"), None, am, meta_source, str(a.get("campaign_id") or "")))
    if store_done and isinstance(store, dict):
        rows.append(row("store", "store", store.get("source") or "Store", None, store, store.get("source")))

    def go(con):
        con.execute("BEGIN")
        try:
            con.execute("DELETE FROM main.live_today WHERE date <> CAST(? AS DATE)", [d])
            con.execute("DELETE FROM main.live_today_info WHERE date <> CAST(? AS DATE)", [d])
            levels = (["account", "campaign"] if meta is not None else []) + (["ad"] if ads is not None else [])                 + (["store"] if store_done else [])
            if levels:
                con.execute(f"DELETE FROM main.live_today WHERE level IN ({', '.join('?' * len(levels))})", levels)
            if rows:
                cols = "date, as_of, level, entity_id, entity_name, objective, " + ", ".join(_LIVE_COLS) + ", source, parent_id"
                con.executemany(f"INSERT INTO main.live_today ({cols}) VALUES ({', '.join('?' * 17)})", rows)
            cur = con.execute("SELECT meta_as_of, store_as_of, meta_source, store_note, cost_usd, seconds, live_status "
                              "FROM main.live_today_info").fetchone()
            cur = list(cur) if cur else [None] * 7
            if meta is not None:
                cur[0], cur[2], cur[4], cur[5] = now, meta_source, cost_usd, seconds
                if live_status is not None:
                    cur[6] = json.dumps(live_status)
            if store_done:
                cur[1], cur[3] = now, store_note
            con.execute("DELETE FROM main.live_today_info")
            con.execute("INSERT INTO main.live_today_info VALUES (CAST(? AS DATE), ?, ?, ?, ?, ?, ?, ?, ?)", [d, now, *cur])
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    _write_retry(root, go)
    _SNAP_CACHE.pop(str(Path(root).resolve()), None)


def _stamp(p: Path):
    try:
        st = p.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _iso(v, n: int = 16) -> str | None:
    return None if v is None else str(v).replace(" ", "T")[:n]


def from_warehouse(root: Path) -> tuple[bool, dict | None]:
    """(has the tables, today's snapshot from main.live_today or None). Cached until the warehouse file changes."""
    root = Path(root)
    db = _db(root)
    if not db.exists():
        return False, None
    key = (_stamp(db), _stamp(db.with_name(db.name + ".wal")), date.today().isoformat())
    hit = _SNAP_CACHE.get(str(root.resolve()))
    if hit and hit[0] == key:
        return hit[1]
    con = None
    for attempt in range(4):
        try:
            from core.memory.read_scope import ro
            con = ro(db)
            break
        except Exception:
            if attempt < 3:
                time.sleep(0.1)
    if con is None:
        return hit[1] if hit else (False, None)
    try:
        have = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main' "
                                          "AND table_name IN ('live_today', 'live_today_info')").fetchall()}
        if len(have) < 2:
            val = (False, None)
        else:
            info = con.execute("SELECT date, as_of, meta_as_of, store_as_of, meta_source, store_note, cost_usd, seconds, "
                               "live_status FROM main.live_today_info").fetchone()
            pcol = "parent_id" if con.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema='main' "
                                              "AND table_name='live_today' AND column_name='parent_id'").fetchone()[0] else "NULL"
            rows = con.execute("SELECT level, entity_id, entity_name, objective, " + ", ".join(_LIVE_COLS)
                               + f", source, {pcol} FROM main.live_today ORDER BY level, spend DESC NULLS LAST").fetchall()
            val = (True, _assemble(info, rows) if info else None)
    except Exception:
        val = (False, None)
    finally:
        con.close()
    _SNAP_CACHE[str(root.resolve())] = (key, val)
    return val


def _assemble(info, rows) -> dict:
    d, as_of, meta_as_of, store_as_of, meta_source, store_note, cost, secs, ls = info
    cols = ("level", "entity_id", "entity_name", "objective", *_LIVE_COLS, "source", "parent_id")
    recs = [dict(zip(cols, r)) for r in rows]
    acct = next((r for r in recs if r["level"] == "account"), None)
    meta = None
    if acct:
        meta = _totals({"spend": _num(acct["spend"]), "purchase_value": _num(acct["revenue"]), "purchases": _num(acct["purchases"]),
                        "impressions": _num(acct["impressions"]), "link_clicks": _num(acct["link_clicks"])})
    camps = []
    for r in recs:
        if r["level"] != "campaign":
            continue
        t = _totals({"spend": _num(r["spend"]), "purchase_value": _num(r["revenue"]), "purchases": _num(r["purchases"]),
                     "impressions": _num(r["impressions"]), "link_clicks": _num(r["link_clicks"])})
        camps.append({"id": r["entity_id"], "name": r["entity_name"] or r["entity_id"], "objective": r["objective"] or "",
                      "purchase_value": round(_num(r["revenue"]), 2), "reach": int(_num(r["reach"])),
                      "landing_page_views": int(_num(r["landing_page_views"])), "add_to_cart": int(_num(r["add_to_cart"])), **t})
    ads = [{"id": r["entity_id"], "name": r["entity_name"] or r["entity_id"], "campaign_id": r["parent_id"] or "",
            "purchase_value": round(_num(r["revenue"]), 2),
            **_totals({"spend": _num(r["spend"]), "purchase_value": _num(r["revenue"]), "purchases": _num(r["purchases"]),
                       "impressions": _num(r["impressions"]), "link_clicks": _num(r["link_clicks"])})}
           for r in recs if r["level"] == "ad"]
    st = next((r for r in recs if r["level"] == "store"), None)
    store = None if st is None else {"revenue": round(_num(st["revenue"]), 2), "orders": int(_num(st["orders"])),
                                     "source": st["source"] or st["entity_name"]}
    try:
        live_status = json.loads(ls) if ls else None
    except ValueError:
        live_status = None
    return {"date": str(d)[:10], "as_of": _iso(meta_as_of or as_of), "store_as_of": _iso(store_as_of), "meta": meta,
            "campaigns": camps, "ads": ads, "live_status": live_status, "meta_source": meta_source, "store": store,
            "store_note": store_note, "cost_usd": cost, "seconds": secs, "from": "warehouse"}


def _legacy(root: Path) -> dict | None:
    p = _path(root)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except (OSError, ValueError):
        return None


def today_data(root: Path) -> dict | None:
    """Today's numbers as one dict (the warehouse's live_today; a brand that has never written it: the old file)."""
    has, s = from_warehouse(root)
    return s if has else _legacy(root)


def snapshot(root: Path) -> dict:
    s = today_data(root)
    if isinstance(s, dict) and s.get("campaigns"):
        s = {**s, "meta": reconcile_snapshot_meta(s.get("meta"), s.get("campaigns"))}
    today = date.today().isoformat()
    return {"date": today, "snapshot": s, "fresh": bool(s and s.get("date") == today), **brand_state(root)}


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


def reconcile_snapshot_meta(meta: dict | None, campaigns: list | None) -> dict:
    """When campaign-level live rows ticked up past account totals between two sequential Meta calls,
    align account-level totals upward to match campaign sums and recompute derived rates."""
    base = dict(meta) if isinstance(meta, dict) else {}
    camps = [c for c in (campaigns or []) if isinstance(c, dict) and c.get("id")]
    if not camps:
        return base
    c_spend = round(sum(_num(c.get("spend")) for c in camps), 2)
    if c_spend <= _num(base.get("spend")):
        return base
    c_rev = round(sum(
        _num(c.get("purchase_value") if c.get("purchase_value") is not None else c.get("revenue"))
        for c in camps
    ), 2)
    c_purch = sum(_num(c.get("purchases")) for c in camps)
    c_imp = sum(_num(c.get("impressions")) for c in camps)
    c_clicks = sum(_num(c.get("link_clicks")) for c in camps)
    reconciled = _totals({
        "spend": c_spend,
        "purchase_value": max(_num(base.get("revenue")), c_rev),
        "purchases": max(_num(base.get("purchases")), c_purch),
        "impressions": max(_num(base.get("impressions")), c_imp),
        "link_clicks": max(_num(base.get("link_clicks")), c_clicks),
    })
    return {**base, **reconciled}


KEYS = ("spend", "purchase_value", "purchases", "impressions", "link_clicks")


def fresh_campaigns(root: Path, day_str: str | None = None) -> dict[str, dict]:
    """{campaign_id: today_metrics} when today's numbers (main.live_today) are for day_str (default today), else {}."""
    want = str(day_str or date.today().isoformat())[:10]
    s = today_data(root)
    if not isinstance(s, dict) or str(s.get("date") or "")[:10] != want:
        return {}
    out: dict[str, dict] = {}
    for c in s.get("campaigns") or []:
        if isinstance(c, dict) and c.get("id"):
            out[str(c["id"])] = c
    return out


def _account_id(root: Path) -> str:
    from core.connect import connections
    return str((connections.load(Path(root)).get("meta") or {}).get("account_id") or "")


def meta_item(root: Path, day: date) -> dict:
    """The sync plan's account-level item, narrowed to one day. Read-only: the same tool and fields as the nightly pull."""
    from core.connect import meta_mcp
    plan_p = Path(root) / "outputs" / "sync" / "meta_mcp_plan.json"
    base = None
    if plan_p.exists():
        try:
            plan = json.loads(plan_p.read_text(encoding="utf-8"))
            base = next((i for i in plan.get("items") or [] if i.get("item") == "account_daily"), None)
        except (OSError, ValueError):
            base = None
    if base:
        it = copy.deepcopy(base)
        it["args"]["time_range"] = json.dumps({"since": day.isoformat(), "until": day.isoformat()})
        it["args"]["time_increment"] = "1"
        it["window"] = [day.isoformat(), day.isoformat()]
        it["why"] = "today so far, for the Today screen (not stored in the warehouse)"
        return it
    acct = _account_id(root)
    if not acct:
        raise RuntimeError("the sync plan has no account_daily item and connections.yaml has no meta.account_id")
    return {
        "item": "account_daily",
        "tool": "ads_get_ad_entities",
        "args": {
            "ad_account_id": acct.removeprefix("act_"),
            "level": "ad_account",
            "time_increment": "1",
            "time_range": json.dumps({"since": day.isoformat(), "until": day.isoformat()}),
            "fields": meta_mcp.FIELDS_BY_LEVEL["ad_account"],
            "object_state": "live",
            "limit": 100,
            "include_additional_context": False,
            "reporting_purpose": ["metric_lookup"],
            "advertiser_job": "report_measure_or_look_up",
        },
        "window": [day.isoformat(), day.isoformat()],
        "why": "today so far, for the Today screen (not stored in the warehouse)",
    }


def campaign_today_item(root: Path, day: date) -> dict | None:
    """Read-only campaign-level insights for today so far (spend, purchases, revenue, clicks per campaign)."""
    from core.connect import meta_mcp
    acct = _account_id(root)
    if not acct:
        return None
    return {
        "item": "campaign_today",
        "tool": "ads_get_ad_entities",
        "args": {
            "ad_account_id": acct.removeprefix("act_"),
            "level": "campaign",
            "time_increment": "1",
            "time_range": json.dumps({"since": day.isoformat(), "until": day.isoformat()}),
            "fields": meta_mcp.FIELDS_BY_LEVEL["campaign"],
            "object_state": "live",
            "limit": 500,
            "include_additional_context": False,
            "reporting_purpose": ["metric_lookup"],
            "advertiser_job": "report_measure_or_look_up",
        },
        "window": [day.isoformat(), day.isoformat()],
        "why": "today's campaign-level spend and revenue so far (not stored in the warehouse)",
    }


def meta_totals(text: str) -> dict:
    from core.connect import meta_mcp
    rows = meta_mcp.insight_rows("account_daily", {"result_raw": text})
    return _totals({k: sum(_num(r.get(k)) for r in rows) for k in KEYS})


def campaign_totals(text: str) -> list[dict]:
    """Parse campaign-level today insights into normalized per-campaign dicts."""
    from core.connect import meta_mcp
    rows = meta_mcp.insight_rows("campaign_daily", {"result_raw": text})
    by_id: dict[str, dict] = {}
    extra_keys = ("reach", "landing_page_views", "add_to_cart")
    for r in rows:
        cid = str(r.get("campaign_id") or "").strip()
        if not cid:
            continue
        cur = by_id.setdefault(cid, {
            "id": cid,
            "name": r.get("campaign_name") or cid,
            "objective": r.get("objective") or "",
            **{k: 0.0 for k in (*KEYS, *extra_keys)},
        })
        if r.get("campaign_name"):
            cur["name"] = r.get("campaign_name")
        if r.get("objective"):
            cur["objective"] = r.get("objective")
        for k in (*KEYS, *extra_keys):
            cur[k] += _num(r.get(k))
    out: list[dict] = []
    for cid, cur in by_id.items():
        if not any(cur[k] > 0 for k in ("spend", "purchase_value", "purchases", "impressions", "link_clicks")):
            continue
        t = _totals(cur)
        out.append({
            "id": cid,
            "name": cur["name"],
            "objective": cur["objective"],
            "purchase_value": round(cur["purchase_value"], 2),
            "reach": int(cur["reach"]),
            "landing_page_views": int(cur["landing_page_views"]),
            "add_to_cart": int(cur["add_to_cart"]),
            **t,
        })
    out.sort(key=lambda x: (-(x.get("spend") or 0), x.get("name") or ""))
    return out


def ad_totals(text: str) -> list[dict]:
    """Today's ad rows so far, one dict per ad (id, name, campaign_id, spend, purchases, purchase_value, ...)."""
    from core.connect import meta_mcp
    by_id: dict[str, dict] = {}
    for r in meta_mcp.insight_rows("ad_daily", {"result_raw": text}):
        aid = str(r.get("ad_id") or "").strip()
        if not aid:
            continue
        cur = by_id.setdefault(aid, {"id": aid, "name": r.get("ad_name") or aid, "campaign_id": str(r.get("campaign_id") or ""),
                                     **{k: 0.0 for k in KEYS}})
        for k in KEYS:
            cur[k] += _num(r.get(k))
    out = [{"id": c["id"], "name": c["name"], "campaign_id": c["campaign_id"], "purchase_value": round(c["purchase_value"], 2),
            **_totals(c)} for c in by_id.values()]
    out.sort(key=lambda x: -(x.get("spend") or 0))
    return out


def meta_today_api(account_id: str, token: str, day: date, transport=None) -> dict:
    """Today's account totals so far through the Graph API with a read-only token (no AI model). The token's scopes are
    checked first and a token that can write is refused, exactly as the history pull does."""
    from core.connect import meta_pull as mp
    client = mp.GraphClient(token, transport=transport, log=lambda *_: None, max_retries=3)
    mp.check_token(client, token)
    act = account_id if str(account_id).startswith("act_") else f"act_{account_id}"
    client.step = "live_today"
    rows = list(client.paged(f"{act}/insights", {"level": "account", "time_increment": "1",
                                                 "time_range": json.dumps({"since": day.isoformat(), "until": day.isoformat()}),
                                                 "fields": "spend,impressions,clicks,inline_link_clicks,actions,action_values"}))
    ms = [mp.metrics(r) for r in rows]
    return _totals({k: sum(_num(m.get(k)) for m in ms) for k in KEYS})


def meta_campaigns_today_api(account_id: str, token: str, day: date, transport=None) -> list[dict]:
    """Today's campaign-level totals via read-only Graph API token (best-effort)."""
    from core.connect import meta_pull as mp
    client = mp.GraphClient(token, transport=transport, log=lambda *_: None, max_retries=2)
    act = account_id if str(account_id).startswith("act_") else f"act_{account_id}"
    client.step = "live_today_campaigns"
    rows = list(client.paged(f"{act}/insights", {
        "level": "campaign", "time_increment": "1",
        "time_range": json.dumps({"since": day.isoformat(), "until": day.isoformat()}),
        "fields": "campaign_id,campaign_name,objective,spend,impressions,reach,clicks,inline_link_clicks,actions,action_values",
    }))
    out: list[dict] = []
    for r in rows:
        cid = str(r.get("campaign_id") or "").strip()
        if not cid:
            continue
        m = mp.metrics(r)
        t = _totals({k: _num(m.get(k)) for k in KEYS})
        out.append({
            "id": cid, "name": r.get("campaign_name") or cid, "objective": r.get("objective") or "",
            "purchase_value": round(_num(m.get("purchase_value")), 2),
            "reach": int(_num(r.get("reach"))),
            "landing_page_views": int(_num(m.get("landing_page_views"))),
            "add_to_cart": int(_num(m.get("add_to_cart"))),
            **t,
        })
    out.sort(key=lambda x: (-(x.get("spend") or 0), x.get("name") or ""))
    return out


def meta_route(root: Path, has_claude) -> dict:
    """How today's Meta numbers can be read here: {"route": "api" | "claude" | None, ...}. The owner's pick in
    connections.yaml (meta.route) comes first; when it cannot run here, the other route is used if it can."""
    from core.connect import connections
    conn = connections.load(Path(root))
    acct = (conn.get("meta") or {}).get("account_id") or ""
    token = os.environ.get("META_ACCESS_TOKEN") or connections.env(Path(root)).get("META_ACCESS_TOKEN")
    wants_api = str((conn.get("meta") or {}).get("route") or "mcp").lower() in ("api", "token")
    api = {"route": "api", "account": acct, "token": token, "label": "Meta API, read-only token"} if token and acct else None
    if api and wants_api:
        return api
    if acct and has_claude():
        return {"route": "claude", "account": acct, "label": "Meta connector in Claude"}
    if api:
        return api
    if not acct:
        return {"route": None, "why": "Add the ad account id (act_...) to connections.yaml to read today's numbers."}
    return {"route": None, "why": "Add a read-only Meta token (META_ACCESS_TOKEN) to this brand's .env to read today's numbers. "
                                  "Where Claude is installed, the Meta connector in Claude works too."}


def store_today(root: Path, day: date, *, allow_mcp: bool = False) -> tuple[dict | None, str | None]:
    """Today's store orders so far from the brand's store source, and a note when they cannot be read now.
    When `allow_mcp=True` and the brand connects to Shopify via Claude's Shopify MCP connector (no API token),
    also pulls recent Shopify orders and lands inputs/orders.csv + inputs/order_lines.csv so Founder, Overview,
    Profit, and Warehouse all update together on a single Refresh."""
    root = Path(root)
    try:
        from core.connect import connections, store_api
        conn = connections.load(root)
        st_cfg = conn.get("store") or {}
        keys = connections.env(root)
        # If Shopify direct API is configured, pull incremental order lines too so warehouse stays current
        if st_cfg.get("route") == "shopify_api" and keys.get("SHOPIFY_ACCESS_TOKEN") and st_cfg.get("domain"):
            try:
                store_api.pull_shopify(root, st_cfg["domain"], keys["SHOPIFY_ACCESS_TOKEN"])
            except Exception:
                pass
        res = store_api.today_totals(root, conn, day)
        if res is not None:
            return res, None
        if allow_mcp:
            from core.connect import shopify_mcp
            ok_mcp, dom = shopify_mcp.can_pull(root, conn)
            if ok_mcp:
                pulled = shopify_mcp.pull(root, dom, days=14, today=day)
                if pulled.get("ok"):
                    return pulled.get("today"), None
                return None, f"Shopify MCP not read: {str(pulled.get('error') or '')[:160]}"
        return None, "This store's orders load overnight."
    except Exception as e:
        return None, f"Store not read: {str(e)[:160]}"


def _sync_downstream_after_live(root: Path, *, rebuild_warehouse: bool = False) -> None:
    """Propagate newly pulled store + live Meta data into warehouse.duckdb, founder report.json, and all caches.
    The sync, the report file and the verify file are written by a short-lived child process (core/alwayson/
    sync_child.py), so their memory goes back to Windows; this process then drops its caches."""
    root = Path(root)
    from core.alwayson import sync_child
    if sync_child.use_child():
        try:
            sync_child.call("downstream_after_live", {"root": str(root), "rebuild_warehouse": rebuild_warehouse})
        except Exception:
            traceback.print_exc()   # each step was best-effort in-process too
        for mod, fn in (("core.console.founder_routes", "clear_cache"), ("core.console.bundle", "invalidate_all_caches")):
            try:
                getattr(__import__(mod, fromlist=[fn]), fn)()
            except Exception:
                pass
        return
    _downstream_work(root, rebuild_warehouse=rebuild_warehouse, clear=True)


def _downstream_work(root: Path, *, rebuild_warehouse: bool, clear: bool) -> None:
    """The steps of _sync_downstream_after_live in order; clear=False leaves this process's caches alone (the child)."""
    root = Path(root)
    if rebuild_warehouse and (root / "warehouse.duckdb").exists():
        try:
            from core.connect import sync as _sync
            _sync.sync(root, no_fetch=True)
        except Exception:
            pass
    try:
        from core.console import founder_routes
        if clear:
            founder_routes.clear_cache()
        if founder_routes.founder_on(root):
            from core.engine import founder as _founder
            rep = _founder.report(root)
            out_p = root / "outputs" / "founder" / "report.json"
            out_p.parent.mkdir(parents=True, exist_ok=True)
            tmp = out_p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
            tmp.replace(out_p)
    except Exception:
        pass
    if clear:
        try:
            from core.console import bundle as _bundle
            _bundle.invalidate_all_caches()
        except Exception:
            pass
    try:
        from core.console import numbers_engine as _ne
        _ne.write_last_verify(root)
    except Exception:
        pass


def refresh(root: Path, runner=None, wait: bool = False, transport=None, include_live_status: bool = True) -> dict:
    """Start a unified live refresh of today so far: Meta (account + campaign today + live ACTIVE status) AND
    the brand's store orders (Shopify API / Shopify MCP / Metabase / WooCommerce), then propagate to warehouse,
    Founder report, and invalidate every cache. runner (tests) stands in for Claude, transport for Graph API."""
    from core.act import mcp_runner
    from core.connect import meta_mcp
    root = Path(root)
    run = runner or mcp_runner
    bk = _brand_key(root)
    with _lock:
        cur_st = _STATES.setdefault(bk, {"state": "idle", "message": None, "started": None, "finished": None})
        if cur_st["state"] == "running":
            return snapshot(root)
        try:
            how = meta_route(root, (lambda: True) if runner else (lambda: bool(run.find_claude())))
        except Exception as e:
            how = {"route": None, "why": f"{type(e).__name__}: {str(e)[:160]}"}
        if not how["route"]:
            cur_st.update(state="failed", message=how["why"], finished=datetime.now().isoformat(timespec="seconds"))
            STATE.update(cur_st)
            return snapshot(root)
        cur_st.update(state="running", message=f"Syncing live Meta & store orders ({how['label']})…",
                      started=datetime.now().isoformat(timespec="seconds"), finished=None)
        STATE.update(cur_st)

    if runner is None and transport is None:
        # The app's own refresh: the ONE hands-free pull (core/alwayson/autosync.py quick). It brings today (and
        # yesterday while it is not final) in one read-only Meta run, writes today's numbers to the warehouse first,
        # then folds yesterday in place. There is no second Meta run for "today".
        def pull():
            from core.alwayson import autosync
            try:
                r = autosync.quick(root, progress=lambda msg, stage=None: _set_state(root, message=msg))
                ms = r.get("meta_store") or {}
                _set_state(root, state="done" if autosync.ok(r) else "failed", message=ms.get("message"),
                           finished=datetime.now().isoformat(timespec="seconds"))
            except Exception as e:
                _set_state(root, state="failed", message=f"{type(e).__name__}: {str(e)[:240]}",
                           finished=datetime.now().isoformat(timespec="seconds"))
        th = threading.Thread(target=pull, name=f"live-pull-{root.name}", daemon=True)
        th.start()
        if wait:
            th.join()
        return snapshot(root)

    def job():
        day = date.today()
        allow_mcp_store = (runner is None and transport is None)
        orders_csv = root / "inputs" / "order_lines.csv"
        orders_mtime_before = orders_csv.stat().st_mtime_ns if orders_csv.exists() else 0
        store_box: dict = {"store": None, "note": None}

        def _pull_store():
            st_res, st_note = store_today(root, day, allow_mcp=allow_mcp_store)
            store_box["store"] = st_res
            store_box["note"] = st_note

        # Run direct-HTTP store pulls (Metabase, Shopify API, WooCommerce) in parallel with Meta;
        # serialize Claude Shopify MCP after Claude Meta MCP so two `claude -p` sessions never contend on MCP auth locks.
        from core.connect import shopify_mcp as _smcp
        uses_mcp_store = allow_mcp_store and _smcp.can_pull(root)[0]
        run_store_parallel = not (how["route"] == "claude" and uses_mcp_store)
        store_th = None
        if run_store_parallel:
            store_th = threading.Thread(target=_pull_store, name=f"live-store-{root.name}", daemon=True)
            store_th.start()
        try:
            cost, secs = None, None
            campaigns: list[dict] = []
            live_status_stats: dict | None = None
            if how["route"] == "api":
                t0 = time.time()
                meta = meta_today_api(how["account"], how["token"], day, transport)
                try:
                    campaigns = meta_campaigns_today_api(how["account"], how["token"], day, transport)
                except Exception:
                    campaigns = []
                secs = round(time.time() - t0, 1)
            else:   # run_pull meters and budget-gates the Claude call itself
                item = meta_item(root, day)
                pull_items = [item]
                camp_it = campaign_today_item(root, day)
                if camp_it is not None:
                    pull_items.append(camp_it)
                if include_live_status and how.get("account"):
                    pull_items.extend(meta_mcp.live_status_items(how["account"]))
                res, r = [], {}
                for attempt in (1, 2, 3):   # the Meta connector is sometimes still loading when a headless Claude starts
                    r = run.run_pull(pull_items, cwd=root, timeout=300, model=mcp_runner.model_for(root))
                    res = r.get("results") or []
                    if res or r.get("waiting") == "budget" or runner or attempt == 3:
                        break
                    _set_state(root, message=f"Meta was still connecting; trying again ({attempt + 1} of 3)…")
                    time.sleep(10 * attempt)   # the connector can take ~20 s to load in a fresh session
                if not res:
                    raise RuntimeError((r.get("error") or "Meta returned nothing")
                                       + ". A read-only Meta token (META_ACCESS_TOKEN) reads today without Claude.")
                acct_res = next((x for x in res if x.get("item") == "account_daily"), None) or res[0]
                meta = meta_totals(acct_res["text"])
                camp_res = [x for x in res if x.get("item") == "campaign_today"]
                if camp_res:
                    try:
                        campaigns = campaign_totals(camp_res[0]["text"])
                    except Exception:
                        campaigns = []
                live_res = [x for x in res if x.get("item") == "live_status"]
                if live_res:
                    live_raws = []
                    for x in live_res:
                        idx = x.get("index")
                        inp = (pull_items[idx].get("args") or {}) if isinstance(idx, int) and 0 <= idx < len(pull_items) else {}
                        live_raws.append({"plan_item": "live_status", "input": inp, "result_raw": x["text"]})
                    try:
                        live_status_stats = meta_mcp.ingest_live_status(root, live_raws)
                        from core.console import insights
                        insights.clear_cache()
                    except Exception:
                        live_status_stats = None
                cost, secs = r.get("cost_usd"), r.get("seconds")
            if store_th is not None:
                store_th.join(timeout=130)
            else:
                _set_state(root, message="Syncing live store orders…")
                _pull_store()
            store, note = store_box["store"], store_box["note"]
            meta = reconcile_snapshot_meta(meta, campaigns)
            snap = {"date": day.isoformat(), "as_of": datetime.now().isoformat(timespec="minutes"), "meta": meta,
                    "campaigns": campaigns, "live_status": live_status_stats,
                    "meta_source": how["label"], "store": store, "store_note": note, "cost_usd": cost, "seconds": secs}
            save(root, day, meta=meta, campaigns=campaigns, store=store, store_note=note, store_done=True,
                 meta_source=how["label"], cost_usd=cost, seconds=secs, live_status=live_status_stats)
            orders_mtime_after = orders_csv.stat().st_mtime_ns if orders_csv.exists() else 0
            _sync_downstream_after_live(root, rebuild_warehouse=(orders_mtime_after != orders_mtime_before))
            done_msg = f"Live Meta & store synced at {snap['as_of'][11:16]}."
            if store is None and note and "overnight" not in note.lower():
                done_msg = f"Meta synced at {snap['as_of'][11:16]} · {note}"
            _set_state(root, state="done", message=done_msg,
                       finished=datetime.now().isoformat(timespec="seconds"))
        except Exception as e:
            if store_th is not None:
                store_th.join(timeout=5)
            _set_state(root, state="failed", message=f"{type(e).__name__}: {str(e)[:240]}",
                       finished=datetime.now().isoformat(timespec="seconds"))

    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return snapshot(root)
