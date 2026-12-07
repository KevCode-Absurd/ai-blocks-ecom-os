"""The Ads Manager screen's data: every campaign, ad set and ad with Meta-style columns for any dates, breakdowns,
and the agent's recommended action per row, all read from the warehouse (read-only, milliseconds).

    GET  /api/manager?from&to&level=campaign|adset|ad[&parent=<id>]      rows, totals, permission, agent priorities
    GET  /api/manager/breakdown?from&to&level&by=<kind>[&ids=a,b]         per-row breakdown (ids empty: the account)
    POST /api/manager/reject {level, id, verdict, label, kind, note}     the owner said no: memory, and muted 14 days
    POST /api/manager/mode {mode: read|draft|publish}                     what a click may do in Meta (owner)

Recommendations use the agent's own pause / scale rules (decision-planner/scripts/pause_rules.py judge(): the same
knobs, break-even ROAS and target CPA as the daily run), applied at each level on the last whole days, so the screen
and the agent never disagree. A recommendation the owner rejected stays hidden for 14 days, or until its verdict
changes. Accepting one makes the same owner ticket as the Ads screen's buttons (core/console/controls.py).
"""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.console import api

LEVELS = {"campaign": ("raw.meta_campaigns", "campaign_id", "campaign_name", None),
          "adset": ("raw.meta_adsets", "adset_id", "adset_name", "campaign_id"),
          "ad": ("raw.meta_ads", "ad_id", "ad_name", "adset_id")}
CHILD = {"campaign": "adset", "adset": "ad"}
BREAKDOWNS = {"age": "Age", "gender": "Gender", "age_gender": "Age and gender", "placement": "Placement",
              "platform": "Platform", "format": "Format", "device": "Device", "region": "Region"}
SUMS = ("spend", "impressions", "reach", "link_clicks", "landing_page_views", "add_to_cart", "purchases", "purchase_value")
MUTE_DAYS = 14
MODES = ("read", "draft", "publish")
_cache: dict = {}
_lock = threading.Lock()


def _num(v, nd=2):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else round(f, nd)


def _one_setting(frame, keys):
    variants = frame.groupby([*keys, "attribution_setting"], as_index=False).agg(last=("date", "max"), days=("date", "nunique"))
    chosen = (variants.sort_values(["last", "days", "attribution_setting"], ascending=[False, False, True])
              .drop_duplicates(keys))
    return frame.merge(chosen[[*keys, "attribution_setting"]], on=[*keys, "attribution_setting"])


def derive(m: dict) -> dict:
    """Meta's columns from the sums: CPM, link CTR, cost per click, cost per landing page view, CPA, ROAS."""
    s, i, c, lpv, p = (float(m.get(k) or 0) for k in ("spend", "impressions", "link_clicks", "landing_page_views", "purchases"))
    v = float(m.get("purchase_value") or 0)
    out = {k: _num(m.get(k), 2 if k in ("spend", "purchase_value") else 0) for k in SUMS}
    out.update(cpm=_num(s * 1000 / i) if i else None, ctr=_num(c * 100 / i, 2) if i else None, cpc=_num(s / c) if c else None,
               cost_lpv=_num(s / lpv) if lpv else None, cpa=_num(s / p, 0) if p else None, roas=_num(v / s) if s else None,
               aov=_num(v / p, 0) if p else None)
    if m.get("gross_profit") is not None and s:
        out["poas"] = _num(float(m["gross_profit"]) / s)
    return out


# ------------------------------------------------------------------ permission: read / draft / publish

def mode_path(root: Path) -> Path:
    return Path(root) / "outputs" / "act" / "mode.json"


def mode(root: Path) -> str:
    """read: nothing reaches Meta (dry run). draft: changes are staged in Meta's draft or made paused, never published
    or switched on. publish: changes go live. Set on the Ads Manager; without a setting, act.dry_run decides."""
    p = mode_path(root)
    try:
        m = json.loads(p.read_text(encoding="utf-8")).get("mode") if p.exists() else None
    except ValueError:
        m = None
    if m in MODES:
        return m
    key = ("mode", str(root), _mtime(Path(root) / "tuning.yaml"))
    if _cache.get("mode_key") != key:
        from core.act import refresh
        _cache.update(mode_key=key, mode_val="read" if refresh.settings(root)["dry_run"] else "publish")
    return _cache["mode_val"]


def set_mode(root: Path, m: str, by: str = "owner") -> dict:
    if m not in MODES:
        raise ValueError("mode must be read, draft or publish")
    p = mode_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"mode": m, "by": by, "at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    return {"mode": m}


# ------------------------------------------------------------------ rows

def _q(con, sql: str, args=()) -> pd.DataFrame:
    try:
        return con.execute(sql, list(args)).df()
    except Exception:
        return pd.DataFrame()


def rows(root: Path, frm: str, to: str, level: str = "campaign", parent: str | None = None, show: str = "delivery",
         include_profit: bool = True) -> dict:
    from core.console import controls, live_today
    t0 = time.perf_counter()
    root = Path(root)
    if level not in LEVELS:
        raise ValueError("level must be campaign, adset or ad")
    tbl, idc, namec, parc = LEVELS[level]
    today_str = date.today().isoformat()
    includes_today = str(to)[:10] >= today_str
    con = api._ro(root)
    try:
        last_wh = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        last_wh_str = str(last_wh)[:10] if last_wh is not None else None
        bud = "try_cast(daily_budget AS DOUBLE)" if level != "ad" else "NULL"
        camp = "campaign_id" if level != "campaign" else "campaign_id"
        where, args = "", []
        if parent:
            if not str(parent).isdigit() or not parc:
                raise ValueError("parent must be a numeric id of the level above")
            where, args = f" WHERE {parc} = ?", [str(parent)]
        ents = _q(con, f"SELECT CAST({idc} AS VARCHAR) id, {namec} AS name, {('CAST(' + parc + ' AS VARCHAR)') if parc else 'NULL'} AS parent, "
                       f"CAST({camp} AS VARCHAR) campaign_id, status, effective_status AS eff, {bud} AS budget FROM {tbl}{where}", args)
        mw, margs = "level = ? AND date BETWEEN ? AND ?", [level, frm, to]
        if parent:
            mw += f" AND CAST({ 'campaign_id' if level == 'adset' else 'adset_id' } AS VARCHAR) = ?"
            margs.append(str(parent))
        m = _q(con, "SELECT CAST(entity_id AS VARCHAR) entity_id, any_value(entity_name) AS name, date, attribution_setting, "
                    + ", ".join(f"CAST(sum({k}) AS DOUBLE) {k}" for k in SUMS)
                    + f" FROM main.meta_daily_insights WHERE {mw} GROUP BY entity_id, date, attribution_setting", margs)
        gp_to = min(str(to)[:10], last_wh_str) if last_wh_str else str(to)[:10]
        gp_frm = min(str(frm)[:10], gp_to)
        ratio, win = api._gp_ratio(con, gp_frm, gp_to)
        kids = {}
        if level in CHILD:
            ctbl, cidc, _, cparc = LEVELS[CHILD[level]]
            k = _q(con, f"SELECT CAST({cparc} AS VARCHAR) p, count(*) n, sum(CASE WHEN upper(effective_status)='ACTIVE' THEN 1 ELSE 0 END) live "
                        f"FROM {ctbl} GROUP BY 1")
            kids = {r["p"]: (int(r["n"]), int(r["live"] or 0)) for r in k.to_dict("records")}
        recs = recommendations(root, con)
    finally:
        con.close()
    poas = win is not None
    agg = {}
    mixed_attribution = m["attribution_setting"].nunique() > 1 if not m.empty else False
    if not m.empty:
        if mixed_attribution:
            m = _one_setting(m, ["entity_id"])
        if poas:
            m = api._with_gp(m, ratio, win)
        cols = list(SUMS) + (["gross_profit"] if poas and "gross_profit" in m else [])
        g = m.groupby("entity_id").agg({**{c: "sum" for c in cols}, "name": "last"})
        agg = {i: r for i, r in zip(g.index, g.to_dict("records"))}

    # Overlay live Today campaign-level metrics when the requested range includes today
    snap_info = live_today.snapshot(root) if includes_today else {}
    snap_obj = snap_info.get("snapshot") if isinstance(snap_info, dict) and snap_info.get("fresh") else None
    today_live_as_of = snap_obj.get("as_of") if isinstance(snap_obj, dict) else None
    today_live_campaigns = bool(isinstance(snap_obj, dict) and isinstance(snap_obj.get("campaigns"), list))
    if includes_today and level == "campaign" and isinstance(snap_obj, dict):
        for tc in snap_obj.get("campaigns") or []:
            cid = str(tc.get("id") or "").strip()
            if not cid:
                continue
            cur = dict(agg.get(cid) or {k: 0.0 for k in SUMS})
            cur["name"] = tc.get("name") or cur.get("name") or cid
            for k in SUMS:
                val = tc.get(k)
                if k == "purchase_value" and val is None:
                    val = tc.get("revenue")
                cur[k] = float(cur.get(k) or 0.0) + float(val or 0.0)
            if poas and win is not None:
                rev_today = float(tc.get("purchase_value") if tc.get("purchase_value") is not None else (tc.get("revenue") or 0.0))
                cur["gross_profit"] = float(cur.get("gross_profit") or 0.0) + (rev_today * float(win))
            agg[cid] = cur

    # Reconcile statuses & append net-new live campaigns/adsets/ads from outputs/console/live_status.json + newer controls
    ls = controls.live_status_data(root)
    ls_key = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}[level]
    ls_by_id = {str(x.get("id")): x for x in ((ls or {}).get(ls_key) or []) if x.get("id")}
    if ls is not None and level in CHILD:
        ckey = {"adset": "adsets", "ad": "ads"}[CHILD[level]]
        pfield = "campaign_id" if CHILD[level] == "adset" else "adset_id"
        live_kids: dict[str, int] = {}
        for x in ls.get(ckey) or []:
            if str(x.get("effective_status") or x.get("status") or "ACTIVE").upper() == "ACTIVE":
                pid = str(x.get(pfield) or "")
                if pid:
                    live_kids[pid] = live_kids.get(pid, 0) + 1
        all_pids = set(kids) | set(live_kids)
        for pid in all_pids:
            old_n, _ = kids.get(pid, (0, 0))
            nl = live_kids.get(pid, 0)
            kids[pid] = (max(old_n, nl), nl)

    ent_records = ents.to_dict("records")
    seen_ent = set()
    for e in ent_records:
        eid = str(e["id"])
        seen_ent.add(eid)
        if ls is not None:
            hit = ls_by_id.get(eid)
            if hit is not None:
                e["status"] = hit.get("status") or "ACTIVE"
                e["eff"] = hit.get("effective_status") or "ACTIVE"
                if hit.get("name"):
                    e["name"] = str(hit["name"])
                if level != "ad" and hit.get("daily_budget") is not None:
                    e["budget"] = hit.get("daily_budget")
            elif str(e.get("eff") or e.get("status") or "").upper() == "ACTIVE":
                e["status"] = "PAUSED"
                e["eff"] = "PAUSED"
    # Append net-new live entities (e.g. launched today, absent from raw.meta_*)
    if ls is not None:
        for eid, x in ls_by_id.items():
            if eid in seen_ent:
                continue
            if str(x.get("effective_status") or x.get("status") or "ACTIVE").upper() != "ACTIVE":
                continue
            p_val = (
                str(x.get("campaign_id")) if level == "adset" and x.get("campaign_id")
                else str(x.get("adset_id")) if level == "ad" and x.get("adset_id")
                else None
            )
            if parent and str(p_val or "") != str(parent):
                continue
            ent_records.append({
                "id": eid,
                "name": x.get("name") or eid,
                "parent": p_val,
                "campaign_id": eid if level == "campaign" else (str(x.get("campaign_id")) if x.get("campaign_id") else None),
                "status": x.get("status") or "ACTIVE",
                "eff": x.get("effective_status") or "ACTIVE",
                "budget": x.get("daily_budget") if level != "ad" else None,
                "launched_today": True,
            })
            seen_ent.add(eid)

    # Apply any verified live control ticket finished after live_status.json["as_of"]
    as_of = str((ls or {}).get("as_of") or "")[:19]
    latest_done: dict[tuple[str, str], dict] = {}
    for c in controls.controls(root, 200)[::-1]:
        if c.get("status") != "done" or c.get("dry_run"):
            continue
        fin = str(c.get("finished") or c.get("at") or "")[:19]
        if as_of and fin and fin <= as_of:
            continue
        clv, ceid = str(c.get("level") or ""), str(c.get("entity_id") or "")
        if clv and ceid:
            latest_done[(clv, ceid)] = c
    if latest_done:
        for e in ent_records:
            c = latest_done.get((level, str(e["id"])))
            if c:
                if c.get("action") == "pause":
                    e["status"], e["eff"] = "PAUSED", "PAUSED"
                elif c.get("action") == "restart":
                    e["status"], e["eff"] = "ACTIVE", "ACTIVE"
                elif c.get("action") == "budget" and c.get("value") is not None and level != "ad":
                    e["budget"] = c.get("value")

    muted = _muted(root)
    out, seen = [], set()
    for e in ent_records:
        i = e["id"]
        seen.add(i)
        x = agg.get(i) or {}
        live = str(e.get("eff") or "").upper() == "ACTIVE"
        if not x and not live and show != "all":
            continue          # no delivery in the dates and not on: shown only with show=all
        r = {"id": i, "level": level, "name": e.get("name") or x.get("name") or i, "parent": e.get("parent"),
             "campaign_id": e.get("campaign_id"), "status": e.get("status"), "effective": e.get("eff"),
             "budget": _num(e.get("budget"), 0), **derive(x)}
        if e.get("launched_today"):
            r["launched_today"] = True
        if level in CHILD:
            n, nl = kids.get(i, (0, 0))
            r["children"], r["children_live"] = n, nl
        rec = recs.get((level, i))
        if rec and (level, i, rec["verdict"]) not in muted:
            r["rec"] = rec if include_profit else {k: v for k, v in rec.items() if k not in {"why", "means", "pause_bar"}}
        out.append(r)
    for i, x in agg.items():   # spent in the dates but missing from the entity table: show (paused if live_status is fresh)
        if i not in seen:
            st_fallback = "PAUSED" if (ls is not None and includes_today and level == "campaign") else None
            eff_fallback = "PAUSED" if st_fallback else "UNKNOWN"
            out.append({"id": i, "level": level, "name": x.get("name") or i, "status": st_fallback,
                        "effective": eff_fallback, **derive(x)})
    out.sort(key=lambda r: (-(r.get("spend") or 0), 0 if str(r.get("effective") or "").upper() == "ACTIVE" else 1, r["name"]))
    tot = {k: sum(float(r.get(k) or 0) for r in out) for k in SUMS}
    if poas:
        tot["gross_profit"] = sum(float((agg.get(r["id"]) or {}).get("gross_profit") or 0) for r in out)
    return {"from": frm, "to": to, "level": level, "parent": parent, "rows": out, "totals": derive(tot), "poas": poas,
            "breakeven_roas": (recs.get("_basis") or {}).get("breakeven_roas") or _breakeven(root), "mode": mode(root), "ms": round((time.perf_counter() - t0) * 1000),
            "breakdowns": BREAKDOWNS, "rec_basis": recs.get("_basis"), "mixed_attribution": mixed_attribution,
            "includes_today": includes_today, "today_live_as_of": today_live_as_of,
            "today_live_campaigns": today_live_campaigns, "live_status_as_of": (ls or {}).get("as_of")}


# ------------------------------------------------------------------ breakdowns

def _months(frm: str, to: str) -> list[str]:
    a, b = pd.Period(frm[:7], "M"), pd.Period(to[:7], "M")
    return [str(p) for p in pd.period_range(a, b, freq="M")]


def breakdown(root: Path, frm: str, to: str, level: str, by: str, ids: list[str] | None = None) -> dict:
    """{groups: {id or "account": [{key, ...metrics}]}, note}. Daily where Meta gives daily (placement, format),
    whole months where it only gives months (age, gender, device, region)."""
    t0 = time.perf_counter()
    if by not in BREAKDOWNS:
        raise ValueError(f"by must be one of {', '.join(BREAKDOWNS)}")
    if level not in LEVELS and level != "account":
        raise ValueError("level must be account, campaign, adset or ad")
    ids = [str(i) for i in (ids or []) if str(i).isdigit()][:500]
    grp = {"account": "'account'", "campaign": "CAST(campaign_id AS VARCHAR)", "adset": "CAST(adset_id AS VARCHAR)",
           "ad": "CAST(ad_id AS VARCHAR)"}[level]
    note, sql, args = None, None, []
    months = _months(frm, to)
    mlist = ", ".join("?" for _ in months)
    sums = ", ".join(f"CAST(sum(try_cast({k} AS DOUBLE)) AS DOUBLE) {k}" for k in SUMS if k != "reach")
    if by in ("placement", "platform"):
        if level not in ("account", "campaign"):
            return {"groups": {}, "note": "Meta gives placements per campaign here; open the campaign's row to see them.", "by": by}
        key = "publisher_platform" if by == "platform" else "publisher_platform || ' · ' || platform_position"
        sql = (f"SELECT {grp} g, {key} k, {sums} FROM raw.meta_campaign_daily_by_placement "
               f"WHERE CAST(date_start AS VARCHAR) BETWEEN ? AND ?")
        args = [frm, to]
    elif by == "format":
        sql = (f"SELECT {grp.replace('campaign_id', 'i.campaign_id').replace('adset_id', 'i.adset_id').replace('ad_id', 'i.ad_id') if level != 'account' else grp} g, "
               f"coalesce(c.format, 'unknown') k, " + ", ".join(f"CAST(sum(i.{k}) AS DOUBLE) {k}" for k in SUMS if k != "reach")
               + " FROM main.meta_daily_insights i LEFT JOIN (SELECT CAST(ad_id AS VARCHAR) ad_id, any_value(format) format FROM main.meta_creatives GROUP BY 1) c "
                 "ON CAST(i.ad_id AS VARCHAR) = c.ad_id WHERE i.level = 'ad' AND i.date BETWEEN ? AND ?")
        args = [frm, to]
    elif by in ("age", "gender", "age_gender"):
        key = {"age": "age", "gender": "gender", "age_gender": "gender || ' ' || age"}[by]
        tbl = "raw.meta_campaign_monthly_by_age_gender" if level in ("account", "campaign") else "raw.meta_ad_monthly_by_age_gender"
        sql = f"SELECT {grp} g, {key} k, {sums} FROM {tbl} WHERE CAST(month AS VARCHAR) IN ({mlist})"
        args = months
        note = f"Meta gives age and gender by whole month: {months[0]}" + (f" to {months[-1]}" if len(months) > 1 else "") + "."
    else:   # device, region
        if level not in ("account", "campaign"):
            return {"groups": {}, "note": f"Meta gives {BREAKDOWNS[by].lower()} per campaign here.", "by": by}
        col = "device_platform" if by == "device" else "region"
        sql = f"SELECT {grp} g, {col} k, {sums} FROM raw.meta_campaign_monthly_by_{by} WHERE CAST(month AS VARCHAR) IN ({mlist})"
        args = months
        note = f"Meta gives {BREAKDOWNS[by].lower()} by whole month: {months[0]}" + (f" to {months[-1]}" if len(months) > 1 else "") + "."
    if ids and level != "account":
        col = {"campaign": "campaign_id", "adset": "adset_id", "ad": "ad_id"}[level]
        pre = "i." if by == "format" else ""
        sql += f" AND CAST({pre}{col} AS VARCHAR) IN ({', '.join('?' for _ in ids)})"
        args += ids
    sql += " GROUP BY 1, 2"
    con = api._ro(Path(root))
    try:
        df = _q(con, sql, args)
    finally:
        con.close()
    groups: dict = {}
    for r in df.to_dict("records"):
        if not (r.get("spend") or r.get("impressions")):
            continue
        groups.setdefault(str(r["g"]), []).append({"key": str(r["k"] or "unknown").replace("_", " "), **derive(r)})
    for g in groups.values():
        g.sort(key=lambda x: -(x.get("spend") or 0))
    return {"groups": groups, "note": note, "by": by, "label": BREAKDOWNS[by], "ms": round((time.perf_counter() - t0) * 1000)}


# ------------------------------------------------------------------ recommendations (the agent's own rules)

def _judge_mod():
    from core.act import refresh
    if str(refresh.DP) not in sys.path:
        sys.path.insert(0, str(refresh.DP))
    import pause_rules
    return pause_rules


def _breakeven(root: Path):
    key = ("be", str(root), _mtime(Path(root) / "warehouse.duckdb"))
    if _cache.get("be_key") != key:
        _cache.update(be_key=key, be_val=api.breakeven(root))
    return _cache["be_val"]


def recommendations(root: Path, con=None) -> dict:
    """{(level, id): rec} for every live campaign, ad set and ad, on the last whole days. Cached until new data."""
    root = Path(root)
    own = con is None
    con = con or api._ro(root)
    try:
        last = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        if last is None:
            return {}
        last = str(last)[:10]
        key = (str(root), last, _mtime(root / "tuning.yaml"), _mtime(root / "warehouse.duckdb"))
        with _lock:
            if _cache.get("recs_key") == key:
                return _cache["recs"]
        start = str((pd.Timestamp(last) - pd.Timedelta(days=120)).date())
        settings = con.execute("""SELECT DISTINCT attribution_setting FROM main.meta_daily_insights
                                  WHERE level='account' AND date BETWEEN ? AND ?""", [start, last]).fetchall()
        values = {r[0] for r in settings}
        setting = "default" if "default" in values else (next(iter(values)) if len(values) == 1 else None)
        if setting is None:
            return {}
        daily = _q(con, "SELECT level, CAST(entity_id AS VARCHAR) campaign_id, entity_name campaign_name, date, attribution_setting, "
                        "CAST(spend AS DOUBLE) spend, CAST(purchase_value AS DOUBLE) purchase_value, CAST(purchases AS DOUBLE) purchases "
                        "FROM main.meta_daily_insights WHERE level IN ('campaign','adset','ad') AND date BETWEEN ? AND ?", [start, last])
        live, budgets = {}, {}
        for lv, (tbl, idc, _, _) in LEVELS.items():
            b = "try_cast(daily_budget AS DOUBLE)" if lv != "ad" else "NULL"
            e = _q(con, f"SELECT CAST({idc} AS VARCHAR) id, effective_status eff, {b} budget FROM {tbl}")
            live[lv] = set(e[e.eff.astype(str).str.upper().eq("ACTIVE")].id) if not e.empty else set()
            budgets[lv] = {r["id"]: r["budget"] for r in e.to_dict("records") if r.get("budget") == r.get("budget") and r.get("budget")}
        acct = _q(con, "SELECT CAST(sum(spend) AS DOUBLE) s, CAST(sum(purchases) AS DOUBLE) p FROM main.meta_daily_insights "
                       "WHERE level='account' AND date > ? AND attribution_setting=?",
                  [str((pd.Timestamp(last) - pd.Timedelta(days=90)).date()), setting])
    finally:
        if own:
            con.close()
    be = _breakeven(root)
    out: dict = {}
    if not be or daily.empty:
        return out
    daily = _one_setting(daily, ["level", "campaign_id"])
    pr = _judge_mod()
    k = pr.knobs(api.tuning(root), root)
    cpa = float(acct.s.iloc[0] or 0) / max(float(acct.p.iloc[0] or 0), 1) if not acct.empty else 0
    cal = None
    cp = root / "inputs" / "sales_calendar.csv"
    if cp.exists():
        try:
            cal = pd.read_csv(cp)
        except Exception:
            cal = None
    for lv in LEVELS:
        d = daily[daily.level == lv].drop(columns=["level"])
        if d.empty or not live[lv]:
            continue
        try:
            v = pr.judge(d, be, cpa, k, live[lv], cal)
        except Exception:
            continue
        evidence_to = str(d["date"].max())[:10]
        by_entity = d.set_index("campaign_id")["attribution_setting"].to_dict()
        for r in v.to_dict("records"):
            rec = _rec(lv, r, budgets[lv].get(r["campaign_id"]), k)
            if rec:
                out[(lv, r["campaign_id"])] = {**rec, "evidence_to": evidence_to,
                                               "evidence_attribution": by_entity.get(r["campaign_id"])}
    out["_basis"] = {"to": last, "window_days": int(k["pause_window_days"]), "breakeven_roas": be, "target_cpa": round(cpa), "attribution_setting": setting,
                     "scale_step_pct": k["scale_step_pct"]}
    with _lock:
        _cache.update(recs_key=key, recs=out)
    return out


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _rec(level: str, r: dict, budget, k: dict) -> dict | None:
    v = r.get("verdict")
    base = {"verdict": v, "why": r.get("reason"), "roas_window": r.get("roas_window"), "pause_bar": r.get("pause_bar"),
            "spend_window": r.get("spend_window"), "days_overdue": r.get("days_overdue") or 0}
    if v == "pause":
        return {**base, "label": "Pause", "action": "pause", "tone": "bad",
                "means": "The agent's pause rule fired: on recent days this loses money after product costs. Pausing stops "
                         "the spend; you can turn it back on any time."}
    if v == "scale":
        step = float(k["scale_step_pct"])
        base["roas_prev_window"] = _num(r.get("roas_prev_window"))
        if budget:
            new = round(float(budget) * (1 + step / 100))
            return {**base, "label": f"Raise budget {step:g}%", "action": "budget", "value": new, "tone": "good",
                    "means": f"Two windows in a row clear break-even with room to spare. Raising the daily budget from "
                             f"{float(budget):,.0f} to {new:,.0f} ({step:g}%, the agent's step) buys more of what is working."}
        return {**base, "label": "Scale it", "action": None, "tone": "good",
                "means": "Profitable with room to spare, but the budget sits on the level above: raise that budget."}
    if v == "hold_for_sale":
        return {**base, "label": "Hold for the sale", "action": None, "tone": "neutral",
                "means": "It would be paused, but a sale is on or close; it is kept running for the sale days."}
    if v == "launch_window":
        return {**base, "label": "Learning: wait", "action": None, "tone": "neutral",
                "means": "Still inside the launch window, so it is not judged on profit yet."}
    return None   # keep: nothing to do


# ------------------------------------------------------------------ the owner's no

def _rejects_path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / "manager_rejects.jsonl"


def _muted(root: Path) -> set:
    p = _rejects_path(root)
    if not p.exists():
        return set()
    cut = (date.today() - timedelta(days=MUTE_DAYS)).isoformat()
    out = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if str(x.get("at", ""))[:10] >= cut:
            out.add((x.get("level"), str(x.get("id")), x.get("verdict")))
    return out


def reject(root: Path, b: dict, who: str = "owner") -> dict:
    """The owner said no to a recommendation: why goes to the agent's memory (a dated episode and, with words, an owner
    fact it reads before suggesting the same again), and the row stops showing it for 14 days."""
    from core.act.approvals import REJECT_REASONS
    from core.memory import agent_memory as mem
    root = Path(root)
    level, eid = str(b.get("level") or ""), str(b.get("id") or "")
    if level not in LEVELS or not eid.isdigit():
        raise ValueError("give the row's level and numeric id")
    kind = str(b.get("kind") or "other")
    if kind not in dict(REJECT_REASONS):
        raise ValueError("kind: one of " + ", ".join(dict(REJECT_REASONS)))
    note = str(b.get("note") or "").strip()[:1000]
    label, name = str(b.get("label") or "the recommendation")[:120], str(b.get("name") or eid)[:200]
    why = dict(REJECT_REASONS)[kind] + (f": {note}" if note else "")
    title = f"{label} on {name}"
    mem.record_episode(root, key=f"reject-reason:AM-{level}-{eid}-{date.today().isoformat()}", date=date.today(), kind="decision",
                       what=f"Owner rejected: {title}", why=why, source="owner", who=who, actor_type="owner",
                       action=b.get("verdict"), entities=[eid])
    out = {"saved": True, "why": why, "muted_days": MUTE_DAYS}
    if note:
        f = mem.remember_fact(root, f"When the agent suggested \"{title}\", the owner said no: {note}",
                              source="owner", kind="preference", subject=eid, by=who)
        out["fact"] = f.get("id")
    p = _rejects_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "level": level, "id": eid,
                             "verdict": b.get("verdict"), "kind": kind, "note": note, "by": who}) + "\n")
    return out
