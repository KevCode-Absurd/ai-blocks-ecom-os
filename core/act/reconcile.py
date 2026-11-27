"""Reconciliation: once a week and once a month, check the warehouse still matches Meta's own totals.

The daily sync fetches only new days plus a short window again, so an old day that changed on Meta's side (a late
correction, a short page in an earlier pull) would otherwise stay wrong for ever. This asks Meta for one total per
window (spend, purchases, purchase value; one call each) and compares it with the warehouse's sum of daily rows.

    windows   last full week (Monday to Sunday) and last full month
    gap       over 1% on any of the three: the window is queued for a re-pull (meta/.sync_state.json repull_windows,
              picked up by the next connector plan or token pull) and flagged on the dashboard
    no gap    a quiet green tick, kept in outputs/sync/reconcile.json
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

TOL = 0.01
METRICS = ("spend", "purchases", "purchase_value")


def windows(today: date) -> dict[str, tuple[date, date]]:
    last_sun = today - timedelta(days=today.weekday() + 1)
    first_this = today.replace(day=1)
    last_month_end = first_this - timedelta(days=1)
    return {f"week_{last_sun - timedelta(days=6)}": (last_sun - timedelta(days=6), last_sun),
            f"month_{last_month_end:%Y-%m}": (last_month_end.replace(day=1), last_month_end)}


def plan_items(account_id: str, today: date, done: set[str] | None = None) -> list[dict]:
    """Read-only connector calls for the windows not reconciled yet: one account total per window."""
    out = []
    for key, (s, e) in windows(today).items():
        if done and key in done:
            continue
        out.append({"item": f"reconcile_{key}", "tool": "ads_get_ad_entities", "window": [str(s), str(e)],
                    "args": {"ad_account_id": account_id.removeprefix("act_"), "level": "ad_account",
                             "time_range": json.dumps({"since": str(s), "until": str(e)}),
                             "fields": ["amount_spent", "omni_purchase", "omni_purchase_values"],
                             "include_additional_context": False, "reporting_purpose": ["metric_lookup"],
                             "advertiser_job": "report_measure_or_look_up"},
                    "why": "one total to check the stored daily rows still match Meta"})
    return out


def api_totals(http, token: str, account_id: str, since: date, until: date, version: str = "v25.0") -> dict:
    """Same totals through a read-only token (the token route)."""
    r = http("GET", f"https://graph.facebook.com/{version}/act_{account_id.removeprefix('act_')}/insights",
             {"fields": "spend,actions,action_values", "time_range": json.dumps({"since": str(since), "until": str(until)}),
              "access_token": token})
    row = (r.get("data") or [{}])[0]

    def act(key):
        for want in ("omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase"):
            for a in row.get(key) or []:
                if a.get("action_type") == want:
                    return float(a["value"])
        return 0.0
    return {"spend": float(row.get("spend") or 0), "purchases": act("actions"), "purchase_value": act("action_values")}


def warehouse_totals(con, since: date, until: date) -> dict:
    r = con.execute("SELECT coalesce(sum(spend),0), coalesce(sum(purchases),0), coalesce(sum(purchase_value),0), count(*) "
                    "FROM main.meta_daily_insights WHERE level = 'account' AND date BETWEEN ? AND ?",
                    [str(since), str(until)]).fetchone()
    return {"spend": float(r[0]), "purchases": float(r[1]), "purchase_value": float(r[2]), "days": int(r[3])}


def compare(wh: dict, meta: dict, days_expected: int, tol: float = TOL) -> dict:
    gaps = {}
    for m in METRICS:
        a, b = float(wh.get(m) or 0), float(meta.get(m) or 0)
        rel = abs(a - b) / b if b else (0.0 if a == 0 else 1.0)
        gaps[m] = {"warehouse": round(a, 2), "meta": round(b, 2), "gap_pct": round(100 * rel, 2)}
    missing = days_expected - int(wh.get("days", days_expected))
    ok = all(g["gap_pct"] <= 100 * tol for g in gaps.values()) and missing <= 0
    return {"ok": ok, "gaps": gaps, "missing_days": max(missing, 0)}


def run(root: Path, con, meta_by_window: dict[str, dict], today: date) -> dict:
    """`meta_by_window`: {window key: Meta's totals}. Writes outputs/sync/reconcile.json and queues re-pulls."""
    root = Path(root)
    path = root / "outputs" / "sync" / "reconcile.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"windows": {}}
    repull = []
    for key, (s, e) in windows(today).items():
        if key not in meta_by_window:
            continue
        res = compare(warehouse_totals(con, s, e), meta_by_window[key], (e - s).days + 1)
        state["windows"][key] = {"since": str(s), "until": str(e), "checked": str(today), **res}
        if not res["ok"]:
            repull.append({"since": str(s), "until": str(e), "why": f"reconcile {key}"})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    sp = root / "meta" / ".sync_state.json"
    st = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    checked_ok = {(v["since"], v["until"]) for v in state["windows"].values() if v.get("ok")}
    keep = [w for w in st.get("repull_windows", []) if (w["since"], w["until"]) not in checked_ok]
    have = {(w["since"], w["until"]) for w in keep}
    new = keep + [w for w in repull if (w["since"], w["until"]) not in have]
    if new != st.get("repull_windows", []) and (new or "repull_windows" in st):
        st["repull_windows"] = new
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(st, indent=2), encoding="utf-8")
    return {"checked": [k for k in meta_by_window], "repull": repull,
            "status": "green" if not repull else "gap", "file": str(path)}


def meta_totals_from_incoming(raw: dict) -> dict:
    """Totals out of a saved connector result (result_raw is the tool's text or JSON)."""
    res = raw.get("result_raw", raw)
    if isinstance(res, str):
        res = json.loads(res)
    ents = res.get("ad_entities") or res.get("entities") or res.get("data") or res.get("results") or [res]
    if isinstance(ents, str):
        ents = json.loads(ents)
    row = ents[0] if ents else {}
    m = row.get("metrics", row)

    def num(k):
        v = m.get(k)
        if isinstance(v, dict):
            v = v.get("value", (v.get("values") or [{}])[0].get("value"))
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0
    return {"spend": num("amount_spent"), "purchases": num("omni_purchase"), "purchase_value": num("omni_purchase_values")}
