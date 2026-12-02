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


def snapshot(root: Path) -> dict:
    p = _path(root)
    try:
        s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        s = None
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
    """{campaign_id: today_metrics} when outputs/live/today.json is fresh for day_str (default today), else {}."""
    want = str(day_str or date.today().isoformat())[:10]
    p = _path(root)
    if not p.exists():
        return {}
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(s, dict) or str(s.get("date") or "")[:10] != want:
        return {}
    out: dict[str, dict] = {}
    for c in s.get("campaigns") or []:
        if isinstance(c, dict) and c.get("id"):
            out[str(c["id"])] = c
    return out


def _account_id(root: Path) -> str:
    from core.connect import connections  # noqa: PLC0415
    return str((connections.load(Path(root)).get("meta") or {}).get("account_id") or "")


def meta_item(root: Path, day: date) -> dict:
    """The sync plan's account-level item, narrowed to one day. Read-only: the same tool and fields as the nightly pull."""
    from core.connect import meta_mcp  # noqa: PLC0415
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
    from core.connect import meta_mcp  # noqa: PLC0415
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
            "filtering": [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}],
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
    from core.connect import meta_mcp  # noqa: PLC0415
    rows = meta_mcp.insight_rows("account_daily", {"result_raw": text})
    return _totals({k: sum(_num(r.get(k)) for r in rows) for k in KEYS})


def campaign_totals(text: str) -> list[dict]:
    """Parse campaign-level today insights into normalized per-campaign dicts."""
    from core.connect import meta_mcp  # noqa: PLC0415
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


def meta_campaigns_today_api(account_id: str, token: str, day: date, transport=None) -> list[dict]:
    """Today's campaign-level totals via read-only Graph API token (best-effort)."""
    from core.connect import meta_pull as mp  # noqa: PLC0415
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


def store_today(root: Path, day: date, *, allow_mcp: bool = False) -> tuple[dict | None, str | None]:
    """Today's store orders so far from the brand's store source, and a note when they cannot be read now.
    When `allow_mcp=True` and the brand connects to Shopify via Claude's Shopify MCP connector (no API token),
    also pulls recent Shopify orders and lands inputs/orders.csv + inputs/order_lines.csv so Founder, Overview,
    Profit, and Warehouse all update together on a single Refresh."""
    root = Path(root)
    try:
        from core.connect import connections, store_api  # noqa: PLC0415
        conn = connections.load(root)
        st_cfg = conn.get("store") or {}
        keys = connections.env(root)
        # If Shopify direct API is configured, pull incremental order lines too so warehouse stays current
        if st_cfg.get("route") == "shopify_api" and keys.get("SHOPIFY_ACCESS_TOKEN") and st_cfg.get("domain"):
            try:
                store_api.pull_shopify(root, st_cfg["domain"], keys["SHOPIFY_ACCESS_TOKEN"])
            except Exception:  # noqa: BLE001
                pass
        res = store_api.today_totals(root, conn, day)
        if res is not None:
            return res, None
        if allow_mcp:
            from core.connect import shopify_mcp  # noqa: PLC0415
            ok_mcp, dom = shopify_mcp.can_pull(root, conn)
            if ok_mcp:
                pulled = shopify_mcp.pull(root, dom, days=14, today=day)
                if pulled.get("ok"):
                    return pulled.get("today"), None
                return None, f"Shopify MCP not read: {str(pulled.get('error') or '')[:160]}"
        return None, "This store's orders load overnight."
    except Exception as e:  # noqa: BLE001  (a key missing or the store refusing: the Meta side still shows)
        return None, f"Store not read: {str(e)[:160]}"


def _sync_downstream_after_live(root: Path, *, rebuild_warehouse: bool = False) -> None:
    """Propagate newly pulled store + live Meta data into warehouse.duckdb, founder report.json, and all caches."""
    root = Path(root)
    if rebuild_warehouse and (root / "warehouse.duckdb").exists():
        try:
            from core.connect import sync as _sync  # noqa: PLC0415
            _sync.sync(root, no_fetch=True)
        except Exception:  # noqa: BLE001
            pass
    try:
        from core.console import founder_routes  # noqa: PLC0415
        founder_routes.clear_cache()
        if founder_routes.founder_on(root):
            from core.engine import founder as _founder  # noqa: PLC0415
            rep = _founder.report(root)
            out_p = root / "outputs" / "founder" / "report.json"
            out_p.parent.mkdir(parents=True, exist_ok=True)
            tmp = out_p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
            tmp.replace(out_p)
    except Exception:  # noqa: BLE001
        pass
    try:
        from core.console import bundle as _bundle  # noqa: PLC0415
        _bundle.invalidate_all_caches()
    except Exception:  # noqa: BLE001
        pass
    try:
        from core.console import numbers_engine as _ne  # noqa: PLC0415
        _ne.write_last_verify(root)
    except Exception:  # noqa: BLE001
        pass


def refresh(root: Path, runner=None, wait: bool = False, transport=None, include_live_status: bool = True) -> dict:
    """Start a unified live refresh of today so far: Meta (account + campaign today + live ACTIVE status) AND
    the brand's store orders (Shopify API / Shopify MCP / Metabase / WooCommerce), then propagate to warehouse,
    Founder report, and invalidate every cache. runner (tests) stands in for Claude, transport for Graph API."""
    from core.act import mcp_runner  # noqa: PLC0415
    from core.connect import meta_mcp  # noqa: PLC0415
    root = Path(root)
    run = runner or mcp_runner
    bk = _brand_key(root)
    with _lock:
        cur_st = _STATES.setdefault(bk, {"state": "idle", "message": None, "started": None, "finished": None})
        if cur_st["state"] == "running":
            return snapshot(root)
        try:
            how = meta_route(root, (lambda: True) if runner else (lambda: bool(run.find_claude())))
        except Exception as e:  # noqa: BLE001  (a broken connections.yaml)
            how = {"route": None, "why": f"{type(e).__name__}: {str(e)[:160]}"}
        if not how["route"]:
            cur_st.update(state="failed", message=how["why"], finished=datetime.now().isoformat(timespec="seconds"))
            STATE.update(cur_st)
            return snapshot(root)
        cur_st.update(state="running", message=f"Syncing live Meta & store orders ({how['label']})…",
                      started=datetime.now().isoformat(timespec="seconds"), finished=None)
        STATE.update(cur_st)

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
        from core.connect import shopify_mcp as _smcp  # noqa: PLC0415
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
                except Exception:  # noqa: BLE001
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
                    except Exception:  # noqa: BLE001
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
                        from core.console import insights  # noqa: PLC0415
                        insights.clear_cache()
                    except Exception:  # noqa: BLE001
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
            p = _path(root)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
            orders_mtime_after = orders_csv.stat().st_mtime_ns if orders_csv.exists() else 0
            _sync_downstream_after_live(root, rebuild_warehouse=(orders_mtime_after != orders_mtime_before))
            done_msg = f"Live Meta & store synced at {snap['as_of'][11:16]}."
            if store is None and note and "overnight" not in note.lower():
                done_msg = f"Meta synced at {snap['as_of'][11:16]} · {note}"
            _set_state(root, state="done", message=done_msg,
                       finished=datetime.now().isoformat(timespec="seconds"))
        except Exception as e:  # noqa: BLE001
            if store_th is not None:
                store_th.join(timeout=5)
            _set_state(root, state="failed", message=f"{type(e).__name__}: {str(e)[:240]}",
                       finished=datetime.now().isoformat(timespec="seconds"))

    th = threading.Thread(target=job, daemon=True)
    th.start()
    if wait:
        th.join()
    return snapshot(root)
