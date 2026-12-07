"""The Overview on the buyer's desk (PRD-buyer-desk.md 5.1): am I making money, and what do I do to each live campaign.
One call gives the screen everything except the headline tiles (those stay on /api/today):

    overview(root, frm, to, money)   {"goal", "window", "metric", "campaigns": {"live", "not_delivering", "non_sales"},
                                      "status_source", "status_as_of", "waiting", "trend_days", "has", "as_of"}
    top_levers(root, ids, money)     {campaign id: top lever}  (waits for the background warm-up; see below)
    ignore(root, body, by)           mute a campaign that is on but not delivering, for N days (default 30)
    non_sales_reason(root, body, by) record why campaigns that don't aim at sales are running; they then stay quiet

    GET  /api/desk/overview?from&to
    GET  /api/desk/overview/levers?ids=1,2,3
    POST /api/desk/ignore      {id, days?: 30 | 0 to unmute}           (editor)
    POST /api/desk/non-sales   {ids: [..] | id, reason}                (editor)

Which campaigns: insights.campaign_sets (live = ACTIVE, an active ad set and ad, spend in the last 7 data days; status
from Meta's live_status.json when fresh). Each live row adds, over the picked window (clipped to the newest data day):
spend, revenue, purchases, the goal metric (insights' choice: POAS when the goal is gross profit and money is visible,
cost per purchase for new customers, else ROAS) and its target (the min ROAS floor for ROAS, 1.0 = break-even for
POAS, none for cost per purchase), a 14-day daily trend of that metric ending on the window's last day, the stance and
the top lever.

The stance ("doing now", 2-4 words), first match wins:
    1. a proposal on this campaign (or its ad sets and ads) waits for the buyer      "Waiting for your yes"
    2. the agent's rule fired on the campaign (manager.recommendations)               "Pause proposed" | "Scaling 20%" | "Cutting 15%"
    3. a change in the last 3 days (owner controls log, newest first)                "Ad set paused", "Budget raised 20%", ...
    4. first spend in the last 7 data days                                            "Learning: new"
    5. the goal metric misses its target                                              "Watching: ROAS under target"
    6. otherwise                                                                      "Holding budget"

The top lever: levers.for_campaign (core/console/levers.py) when that module exists, else the first lever of
insights.brief. Both run a full analysis (about 0.4 s a campaign cold), so overview() never waits for them: it returns
the lever when it is already worked out, else the agent's rule lever (pause or budget) or none with lever_pending true,
and starts a background warm-up. GET desk/overview/levers waits for the warm-up and returns the levers; it also leaves
each campaign's brief in insights' cache, so "Analyse" opens at once.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from core.console import api, goal_prefs, insights
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

TREND_DAYS = 14
RECENT_CHANGE_DAYS = 3
NEW_DAYS = 7
IGNORE_DAYS = 30
STAGE_WORDS = {"campaign": "", "adset": "Ad set ", "ad": "Ad "}


def _f(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if f != f else f


def _r(v, nd=2):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return round(f, nd) if nd else int(round(f))


def _day(d, n: int = 0) -> str:
    return str(date.fromisoformat(str(d)[:10]) + timedelta(days=n))


def _desk_dir(root: Path) -> Path:
    return Path(root) / "outputs" / "desk"


def _read(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def ignored_path(root: Path) -> Path:
    return _desk_dir(root) / "ignored.json"


def non_sales_path(root: Path) -> Path:
    return _desk_dir(root) / "non_sales.json"


# ------------------------------------------------------------------ reads

def _window(last: str, frm, to) -> tuple[str, str]:
    t = str(to)[:10] if to else last
    t = min(t, last)
    f = str(frm)[:10] if frm else _day(t, -29)
    f = min(f, t)
    return f, t


def _daily(con, ids: list[str], start: str, to: str):
    """Campaign days for these campaigns: one attribution setting per campaign day (insights._one_sql)."""
    if not ids:
        return None
    marks = ", ".join("?" for _ in ids)
    sql = ("SELECT CAST(date AS VARCHAR) date, CAST(entity_id AS VARCHAR) id, attribution_setting, CAST(spend AS DOUBLE) spend, "
           "CAST(purchase_value AS DOUBLE) purchase_value, CAST(purchases AS DOUBLE) purchases FROM main.meta_daily_insights "
           f"WHERE level='campaign' AND date BETWEEN ? AND ? AND CAST(entity_id AS VARCHAR) IN ({marks})")
    df = insights._q(con, insights._one_sql(sql, "id", ["id", "date"]), [start, to, *ids])
    for k in ("spend", "purchase_value", "purchases"):
        df[k] = df[k].astype(float).fillna(0.0) if not df.empty else df[k]
    return df


def _first_spend(con, ids: list[str]) -> dict:
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = con.execute(f"SELECT CAST(entity_id AS VARCHAR), min(date) FROM main.meta_daily_insights WHERE level='campaign' "
                       f"AND spend > 0 AND CAST(entity_id AS VARCHAR) IN ({marks}) GROUP BY 1", ids).fetchall()
    return {r[0]: str(r[1])[:10] for r in rows if r[1] is not None}


def _parents(con, ids: set[str]) -> dict:
    """{ad set or ad id: campaign id} for the given ids (from the daily rows, which carry campaign_id)."""
    ids = {str(i) for i in ids if i}
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = con.execute(f"SELECT DISTINCT CAST(entity_id AS VARCHAR), CAST(campaign_id AS VARCHAR) FROM main.meta_daily_insights "
                       f"WHERE level IN ('adset', 'ad') AND CAST(entity_id AS VARCHAR) IN ({marks})", list(ids)).fetchall()
    return {r[0]: r[1] for r in rows if r[1]}


def _waiting(root: Path, con) -> list[dict]:
    """The agent's proposals that wait for the buyer (as on the Actions screen): routed ask_owner, not yet decided."""
    run = _read(Path(root) / "outputs" / "act" / "daily_run.json")
    tk = api._tickets(root) if (Path(root) / "outputs" / "act" / "tickets.json").exists() else {}
    asks = [r for r in run.get("tickets") or [] if r.get("route") == "ask_owner" and r.get("ticket_id")]
    if not asks:
        return []
    marks = ", ".join("?" for _ in asks)
    try:
        done = {r[0] for r in con.execute(f"SELECT DISTINCT ticket_id FROM decision_ledger WHERE event_type IN ('approved', 'rejected') "
                                          f"AND ticket_id IN ({marks})", [r["ticket_id"] for r in asks]).fetchall()}
    except Exception:
        done = set()
    out = []
    for r in asks:
        if r["ticket_id"] in done:
            continue
        t = tk.get(r["ticket_id"]) or {}
        out.append({"ticket_id": r["ticket_id"], "level": t.get("level"), "entity_id": str(t.get("entity_id") or "")})
    return out


def _changes(root: Path) -> list[dict]:
    try:
        from core.console import controls
        return controls.controls(root, 80)
    except Exception:
        return []


def _recs(root: Path) -> dict:
    try:
        from core.console import manager
        return manager.recommendations(root)
    except Exception:
        return {}


# ------------------------------------------------------------------ the stance

def _pct(a, b) -> int | None:
    a, b = _f(a), _f(b)
    return int(round((a / b - 1) * 100)) if a and b else None


def _change_words(c: dict) -> str:
    lvl = STAGE_WORDS.get(str(c.get("level")), "")
    a = c.get("action")
    if a == "pause":
        return f"{lvl}paused".capitalize() if lvl else "Paused"
    if a == "restart":
        return f"{lvl}turned on".capitalize() if lvl else "Turned on"
    if a == "budget":
        p = _pct(c.get("value") or c.get("budget_after"), c.get("budget_before"))
        if p is None:
            return "Budget changed"
        return f"Budget {'raised' if p > 0 else 'cut'} {abs(p)}%"
    if a == "placements":
        return "Placements trimmed"
    if a == "launch":
        return "New ad launched"
    return "Changed"


def _stance(cid: str, row: dict, rec: dict | None, waiting: list[dict], change: dict | None, first_spend: str | None,
            last: str, metric_label: str) -> dict:
    if waiting:
        n = len(waiting)
        return {"text": "Waiting for your yes", "tone": "attention",
                "detail": f"{n} proposal{'s' if n > 1 else ''} on this campaign wait{'' if n > 1 else 's'} in Actions.",
                "href": "#actions"}
    if rec and rec.get("action") == "pause":
        return {"text": "Pause proposed", "tone": "attention", "detail": rec.get("why") or "The agent's pause rule fired."}
    if rec and rec.get("action") == "budget" and rec.get("value"):
        p = _pct(rec.get("value"), row.get("daily_budget"))
        if p:
            return {"text": f"{'Scaling' if p > 0 else 'Cutting'} {abs(p)}%", "tone": "neutral",
                    "detail": rec.get("why") or rec.get("label") or "The agent's budget rule."}
    if change:
        when = str(change.get("at") or "")[:10]
        dry = change.get("status") == "dry_run" or change.get("dry_run")
        name = change.get("entity_name")
        detail = (change.get("result") or f"{_change_words(change)}{' ' + name if name else ''}") + (f" on {when}" if when else "")
        return {"text": _change_words(change), "tone": "neutral", "detail": detail + (" (dry run, nothing sent to Meta)." if dry else "."),
                "at": when}
    if row.get("launched_today"):
        nas = row.get("live_adsets")
        nad = row.get("live_ads")
        kids = f" with {nas} ad set{'s' if nas != 1 else ''} and {nad} ad{'s' if nad != 1 else ''}" if nas is not None and nad is not None else ""
        return {"text": "Launched today · live", "tone": "neutral",
                "detail": f"Launched in Meta since the last warehouse pull{kids}. Give it a few days before judging."}
    if first_spend and first_spend > _day(last, -NEW_DAYS):
        return {"text": "Learning: new", "tone": "neutral", "detail": f"First spend on {first_spend}. Give it a week before judging it."}
    v, t, m = row.get("value"), row.get("target"), row.get("metric")
    if v is not None and t is not None and (v > t if m == "cpa" else v < t):
        return {"text": f"Watching: {metric_label} under target" if m != "cpa" else "Watching: cost over target",
                "tone": "attention", "detail": f"{metric_label} {v:g} vs the target {t:g}."}
    return {"text": "Holding budget", "tone": "good", "detail": "On target. No change planned."}


# ------------------------------------------------------------------ levers

VERB = {"pause": "Pause", "restart": "Turn on", "budget": "Set budget", "exclude_placement": "Exclude",
        "shift_budget": "Move budget to", "test": "Test"}


def _inr(v) -> str:
    return insights._inr(v)


def _lever(lv: dict | None, cid: str, row: dict | None = None) -> dict | None:
    """A lever in the row's words: {kind, level, id, name, value, text, effect_week_inr, confidence}. Takes both shapes:
    levers.for_campaign (target_id, target_name, verb, current, proposed) and insights (id, name, value)."""
    if not isinstance(lv, dict) or not lv.get("kind"):
        return None
    kind, level = lv.get("kind"), lv.get("level")
    tid = str(lv.get("target_id") or lv.get("id") or "") if "target_id" in lv else str(lv.get("id") or "")
    name = lv.get("target_name") or lv.get("name") or ""
    value = lv.get("proposed") if kind == "budget" and lv.get("proposed") is not None else lv.get("value")
    whole = level == "campaign" and tid == str(cid)
    text = lv.get("label") or lv.get("title")
    if not text and kind == "budget" and value:
        cur = lv.get("current") if lv.get("current") is not None else ((row or {}).get("daily_budget") if whole else None)
        p = _pct(value, cur)
        text = (f"{'Raise' if p > 0 else 'Cut'} budget {abs(p)}%" if p else f"Budget to {_inr(value)}/day") + ("" if whole or not name else f" on {name}")
    if not text and kind in ("pause", "restart") and whole:
        text = f"{VERB[kind]} this campaign"
    if not text and kind == "exclude_placement":
        text = f"Exclude {name}".strip()
    if not text and kind == "test":
        text = f"Test idea: {name}" if name else "Test idea"
    if not text:
        verb = lv.get("verb") or VERB.get(kind, str(kind).replace("_", " ").capitalize())
        text = f"{verb} {name}".strip() if name and name.lower() not in verb.lower() else verb
    return {"kind": kind, "level": level, "id": tid or None, "name": name or None, "value": value,
            "text": text, "effect_week_inr": _r(lv.get("effect_week_inr"), 0), "confidence": lv.get("confidence"),
            "lever_id": lv.get("id") if "target_id" in lv else None}


def _levers_mod():
    try:
        from core.console import levers
    except Exception:
        return None
    return levers if callable(getattr(levers, "for_campaign", None)) else None


def _first_lever(got) -> dict | None:
    if isinstance(got, dict):
        got = got.get("levers") or got.get("items") or []
    for lv in got or []:
        if isinstance(lv, dict) and lv.get("kind") and lv.get("status") not in ("rejected", "applied", "done"):
            return lv
    return None


_warm: dict = {}           # (root, data key, money) -> {"thread", "levers": {cid: lever}}
_warm_lock = threading.Lock()


def _data_key(root: Path) -> tuple:
    root = Path(root)
    return (insights._mtime(root / "warehouse.duckdb"), insights._mtime(root / "warehouse.duckdb.wal"),
            insights._mtime(root / "outputs" / "console" / "live_status.json"),
            insights._mtime(root / "outputs" / "live" / "today.json"),
            insights._mtime(goal_prefs.path(root)), insights._mtime(root / "goal.yaml"),
            insights._mtime(root / "outputs" / "act" / "controls.jsonl"))


def _compute_lever(root: Path, cid: str, money: bool, row: dict | None) -> dict | None:
    mod = _levers_mod()
    if mod is not None:
        try:
            try:
                got = mod.for_campaign(root, cid, money=money)
            except TypeError:
                got = mod.for_campaign(root, cid)
            lv = _lever(_first_lever(got), cid, row)
            if lv:
                return lv
        except Exception:
            pass
    try:
        b = insights.brief(root, cid, money=money)
    except Exception:
        return None
    return _lever(_first_lever(b.get("top_levers")), cid, row)


def _warm_entry(root: Path, ids: list[str], money: bool, rows: dict | None = None) -> dict:
    """Start (once per data version) the background work for these campaigns' levers and briefs."""
    root = Path(root)
    key = (str(root), _data_key(root), bool(money))
    with _warm_lock:
        e = _warm.get(key)
        if e is None:
            for k in [k for k in _warm if k[0] == key[0]]:
                _warm.pop(k, None)
            e = _warm[key] = {"levers": {}, "threads": {}}
        todo = [i for i in ids if i not in e["levers"] and i not in e["threads"]]
        for cid in todo:
            def run(cid=cid):
                e["levers"][cid] = _compute_lever(root, cid, money, (rows or {}).get(cid))
            th = threading.Thread(target=run, name=f"desk-lever-{cid}", daemon=True)
            e["threads"][cid] = th
            th.start()
    return e


def top_levers(root: Path, ids: list[str], money: bool = True, timeout: float = 20.0) -> dict:
    """{campaign id: top lever or None}, waiting up to `timeout` seconds for the warm-up."""
    ids = [str(i) for i in ids if str(i).strip()]
    e = _warm_entry(root, ids, money)
    for cid in ids:
        th = e["threads"].get(cid)
        if th is not None:
            th.join(timeout)
    return {cid: e["levers"].get(cid) for cid in ids}


# ------------------------------------------------------------------ the overview

def _metric_label(m: str) -> str:
    return {"poas": "POAS", "roas": "ROAS", "cpa": "Cost per purchase"}[m]


def overview(root: Path, frm: str | None = None, to: str | None = None, money: bool = True, warm: bool = True) -> dict:
    root = Path(root)
    goal = goal_prefs.get(root)
    today_str = date.today().isoformat()
    req_frm = str(frm)[:10] if frm else None
    req_to = str(to)[:10] if to else None
    includes_today = bool(req_to and req_to >= today_str and (not req_frm or req_frm <= today_str))
    today_only = bool(includes_today and req_frm == today_str)
    with ThreadPoolExecutor(max_workers=3) as ex:   # three independent reads, each with its own connection
        f_sets = ex.submit(insights.campaign_sets, root)
        f_recs = ex.submit(_recs, root)
        f_changes = ex.submit(_changes, root)
        con = api._ro(root)
        try:
            last = insights._last_date(con)
            sets = f_sets.result()
            live = sets.get("live") or []
            ids = [c["id"] for c in live]
            if last is None:
                frm2 = to2 = None
                df, first, ratio, win, waiting, parents = None, {}, None, None, _waiting(root, con), {}
            else:
                if includes_today:
                    to2 = today_str
                    frm2 = min(req_frm or _day(to2, -29), to2)
                    wh_to = min(to2, last)
                else:
                    frm2, to2 = _window(last, frm, to)
                    wh_to = to2
                start = min(frm2, _day(wh_to, -(TREND_DAYS - 1)))
                df = _daily(con, ids, start, wh_to)
                first = _first_spend(con, ids)
                gp_goal = money and goal["first"] == "gp_after_ads"   # POAS needs the store's margins by day
                gp_start = min(start, _day(wh_to, -29)) if includes_today else start
                ratio, win = api._gp_ratio(con, gp_start, wh_to) if gp_goal else (None, None)
                waiting = _waiting(root, con)
                changes = f_changes.result()
                want = {str(c.get("entity_id")) for c in changes if c.get("level") in ("adset", "ad")}
                want |= {w["entity_id"] for w in waiting if w.get("level") in ("adset", "ad")}
                parents = _parents(con, want)
        finally:
            con.close()
        recs = f_recs.result()
        changes = f_changes.result()

    metric, unit = insights._goal_metric(goal["first"], money, win is not None)
    mlabel = _metric_label(metric)
    floors = goal.get("floors") or {}
    target = (floors.get("min_roas") if metric == "roas" else 1.0 if metric == "poas" else None)
    target_label = "floor" if metric == "roas" else "break-even" if metric == "poas" else None
    if df is not None and not df.empty and metric == "poas":
        df = api._with_gp(df, ratio, win)
    trend_end = min(to2, last) if (to2 and last) else to2
    days = [_day(trend_end, -i) for i in range(TREND_DAYS - 1, -1, -1)] if trend_end else []

    camp_of = lambda level, eid: str(eid) if level == "campaign" else parents.get(str(eid))
    recent = _day(last, -RECENT_CHANGE_DAYS) if last else None
    change_by: dict = {}
    for c in changes:   # newest first
        cid = camp_of(c.get("level"), c.get("entity_id"))
        if cid and cid not in change_by and c.get("status") != "failed" and str(c.get("at") or "")[:10] > (recent or ""):
            change_by[cid] = c
    wait_by: dict = {}
    for w in waiting:
        cid = camp_of(w.get("level"), w.get("entity_id"))
        if cid:
            wait_by.setdefault(cid, []).append(w)

    e = None
    if warm and ids:
        e = _warm_entry(root, ids, money, {c["id"]: c for c in live})
    rows = []
    for c in live:
        cid = c["id"]
        d = df[df.id == cid] if df is not None and not df.empty else None
        win_d = d[(d.date >= frm2) & (d.date <= to2)] if d is not None else None
        sp = float(win_d.spend.sum()) if win_d is not None else 0.0
        rev = float(win_d.purchase_value.sum()) if win_d is not None else 0.0
        pur = float(win_d.purchases.sum()) if win_d is not None else 0.0
        gp = float(win_d.gross_profit.sum()) if win_d is not None and metric == "poas" else None
        has_wh_today = bool(win_d is not None and not win_d.empty and (win_d.date == today_str).any())
        by_day = {r["date"]: r for r in d.to_dict("records")} if d is not None else {}

        def day_val(x):
            if not x or not x["spend"]:
                return None
            if metric == "poas":
                return _r(x.get("gross_profit") / x["spend"]) if x.get("gross_profit") == x.get("gross_profit") else None
            if metric == "cpa":
                return _r(x["spend"] / x["purchases"], 0) if x["purchases"] else None
            return _r(x["purchase_value"] / x["spend"])
        t_sp = _f(c.get("today_spend"))
        t_rev = _f(c.get("today_revenue"))
        t_pur = _f(c.get("today_purchases"))
        using_today = False
        if today_only:
            if (not has_wh_today) or (t_sp > sp):
                sp, rev, pur = t_sp, t_rev, t_pur
                gp = (t_rev * float(win)) if (metric == "poas" and win is not None) else None
            using_today = True
        elif includes_today:
            if (not has_wh_today) and t_sp > 0.0:
                sp += t_sp
                rev += t_rev
                pur += t_pur
                if metric == "poas" and win is not None:
                    gp = (gp or 0.0) + (t_rev * float(win))
                using_today = (sp == t_sp)
        elif sp == 0.0 and t_sp > 0.0:
            sp, rev, pur = t_sp, t_rev, t_pur
            gp = (t_rev * float(win)) if (metric == "poas" and win is not None) else None
            using_today = True
        val = (gp / sp if metric == "poas" and sp and gp is not None
               else rev / sp if metric == "roas" and sp
               else sp / pur if metric == "cpa" and pur else None)
        row = {"id": cid, "name": c["name"], "objective": c.get("objective"), "budget_level": c.get("budget_level"),
               "daily_budget": c.get("daily_budget"), "live_adsets": c.get("live_adsets"), "live_ads": c.get("live_ads"),
               "launched_today": bool(c.get("launched_today")),
               "metrics_source": "today_live" if using_today else "warehouse",
               "today_spend": c.get("today_spend"), "today_revenue": c.get("today_revenue"),
               "today_purchases": c.get("today_purchases"), "today_roas": c.get("today_roas"),
               "spend": _r(sp, 0), "revenue": _r(rev, 0), "purchases": _r(pur, 0), "metric": metric,
               "value": _r(val, 0 if metric == "cpa" else 2), "target": target,
               "roas": _r(rev / sp) if sp else None,
               "trend": [day_val(by_day.get(x)) for x in days]}
        rec = recs.get(("campaign", cid))
        row["stance"] = _stance(cid, row, rec, wait_by.get(cid, []), change_by.get(cid), first.get(cid), last, mlabel)
        lv = e["levers"].get(cid) if e is not None and cid in e["levers"] else None
        pending = e is not None and cid not in e["levers"]
        if lv is None and pending:   # not worked out yet: the agent's rule lever, if its rule fired
            lv = _lever(insights._rec_lever(rec, cid, c["name"]), cid, row) if rec else None
        row["top_lever"], row["lever_pending"] = lv, pending
        rows.append(row)

    ign = _read(ignored_path(root))
    today = date.today().isoformat()
    nd, muted = [], 0
    for c in sets.get("not_delivering") or []:
        until = (ign.get(c["id"]) or {}).get("until")
        if until and until >= today:
            muted += 1
            continue
        nd.append({"id": c["id"], "name": c["name"], "daily_budget": c.get("daily_budget"), "budget_level": c.get("budget_level"),
                   "last_spend_date": c.get("last_spend_date"), "reason": c.get("reason")})
    why = _read(non_sales_path(root))
    ns = [{"id": c["id"], "name": c["name"], "objective": c.get("objective"), "spend_7d": c.get("spend_7d")}
          for c in sets.get("non_sales") or [] if not (why.get(c["id"]) or {}).get("reason")]
    try:
        from core.console import desk_routes
        has = {"explain": "desk/explain" in desk_routes.POST, "levers": _levers_mod() is not None}
    except Exception:
        has = {"explain": False, "levers": False}
    return {"goal": {"first": goal["first"], "order": goal["order"], "floors": floors, "mode_line": goal["mode_line"],
                     "labels": goal.get("labels"), "defaults": goal.get("defaults")},
            "window": {"from": frm2, "to": to2}, "metric": metric, "metric_label": mlabel, "effect_unit": unit,
            "target": target, "target_label": target_label, "trend_days": days,
            "campaigns": {"live": rows, "not_delivering": nd, "non_sales": ns,
                          "muted": muted, "non_sales_explained": len(sets.get("non_sales") or []) - len(ns)},
            "status_source": sets.get("status_source"), "status_as_of": sets.get("status_as_of"),
            "waiting": len(waiting), "has": has, "as_of": last}


# ------------------------------------------------------------------ writes

def _ids(body: dict) -> list[str]:
    ids = body.get("ids")
    if ids is None and body.get("id") is not None:
        ids = [body.get("id")]
    if isinstance(ids, str):
        ids = [x for x in ids.split(",")]
    out = [str(x).strip() for x in ids or [] if str(x).strip()]
    if not out or not all(x.isdigit() for x in out):
        raise ValueError("give the campaign id (numeric) as id, or a list as ids")
    return out


def ignore(root: Path, body: dict, by: str = "owner") -> dict:
    body = body or {}
    ids = _ids(body)
    try:
        days = int(body.get("days", IGNORE_DAYS))
    except (TypeError, ValueError):
        raise ValueError("days must be a whole number (0 to unmute)") from None
    if not 0 <= days <= 365:
        raise ValueError("days must be between 0 and 365")
    p = ignored_path(root)
    d = _read(p)
    until = (date.today() + timedelta(days=days)).isoformat()
    for i in ids:
        if days == 0:
            d.pop(i, None)
        else:
            d[i] = {"until": until, "by": by, "at": datetime.now().isoformat(timespec="seconds"),
                    "why": str(body.get("why") or "On but not delivering: muted")[:200]}
    _write(p, d)
    return {"ok": True, "ids": ids, "until": until if days else None, "ignored": d}


def non_sales_reason(root: Path, body: dict, by: str = "owner") -> dict:
    body = body or {}
    ids = _ids(body)
    reason = str(body.get("reason") or "").strip()
    p = non_sales_path(root)
    d = _read(p)
    for i in ids:
        if not reason:
            d.pop(i, None)
        else:
            d[i] = {"reason": reason[:300], "by": by, "at": datetime.now().isoformat(timespec="seconds")}
    _write(p, d)
    return {"ok": True, "ids": ids, "reasons": d}


# ------------------------------------------------------------------ routes

def _money(ctx) -> bool:
    return not (ctx or {}).get("nomoney")


@route_get("desk/overview")
def _route_overview(root, q, ctx):
    q = q or {}
    return overview(root, q.get("from"), q.get("to"), money=_money(ctx))


@route_get("desk/overview/levers")
def _route_levers(root, q, ctx):
    ids = [x for x in str((q or {}).get("ids") or "").split(",") if x.strip()]
    if not ids:
        ids = [c["id"] for c in insights.campaign_sets(root).get("live") or []]
    return {"levers": top_levers(root, ids, money=_money(ctx))}


@route_post("desk/ignore", role="editor", write=True)
def _route_ignore(root, body, ctx):
    return ignore(root, body, (ctx or {}).get("by") or "owner")


@route_post("desk/non-sales", role="editor", write=True)
def _route_non_sales(root, body, ctx):
    return non_sales_reason(root, body, (ctx or {}).get("by") or "owner")
