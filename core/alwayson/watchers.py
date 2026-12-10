"""Watchers: cheap checks on the warehouse that wake the agent between daily runs. Code only, no AI, read-only.

A tick runs them (timer `job:watch`, every 15 minutes by default). Each finding is a signal:
    {"type", "entity", "day", "severity": "urgent" | "notable", "money": rupees at stake, "text", "data"}
and becomes one inbox event with the external id `signal:<type>:<entity>:<day>`, so the same finding wakes the agent
at most once a day however often the watchers run.

The checks (thresholds are tuning knobs under alwayson.*, so a brand can tune them):
    data_stale        the newest Meta or store day is 2+ days old: every other answer is built on old numbers
    spend_jump        account spend on the latest day is over watch_spend_jump x its 14-day median
    roas_drop         account ROAS on the latest day is under watch_drop x its 14-day median (with real spend)
    orders_drop       store orders on the latest day are under watch_drop x the 14-day median
    spend_no_sales    a campaign spent at least 2 typical CPAs (and watch_min_daily_spend) with no purchase
    conversions_pending  the latest day has spend but no purchase numbers yet (empty, not zero): no ROAS verdict
"Latest day" is the newest day in the data, so a late sync does not look like a crash; data_stale covers lateness.
Why: the book's reflex layer (if-then triggers in plain code) and CS329Z lecture 19 (triggers are events, not only
a clock). The agent was blind between daily runs.
"""

from __future__ import annotations

import statistics
from datetime import date
from pathlib import Path

from core.alwayson import store


def knobs(root: Path) -> dict:
    from core.engine.tuning import Tuning
    t = Tuning(root)
    return {"min_spend": float(t.get("alwayson.watch_min_daily_spend", 1000)),
            "jump": float(t.get("alwayson.watch_spend_jump", 1.5)), "drop": float(t.get("alwayson.watch_drop", 0.6))}


def _median(xs: list[float]) -> float:
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else 0.0


def _rs(x: float) -> str:
    return f"Rs {x:,.0f}"


def account_days(w, days: int = 15) -> list[dict]:
    """The last `days` account-level days from meta_daily_insights, oldest first."""
    # Meta leaves an action out when its count is 0. So a day with add-to-carts or checkouts but no purchases is a
    # real 0 purchases (landed), not a half-loaded day. Only a day with no actions at all is still waiting.
    try:
        rows = w.execute("SELECT date, SUM(spend), SUM(purchases), SUM(purchase_value), SUM(add_to_cart), "
                         "SUM(initiate_checkout) FROM meta_daily_insights "
                         "WHERE level = 'account' GROUP BY date ORDER BY date DESC LIMIT ?", [days]).fetchall()
    except Exception:       # an older warehouse without the funnel columns
        rows = [(*r, None, None) for r in w.execute(
            "SELECT date, SUM(spend), SUM(purchases), SUM(purchase_value) FROM meta_daily_insights "
            "WHERE level = 'account' GROUP BY date ORDER BY date DESC LIMIT ?", [days]).fetchall()]
    return [{"day": r[0], "spend": float(r[1] or 0), "landed": any(x is not None for x in (r[2], r[4], r[5])),
             "purchases": float(r[2] or 0), "value": float(r[3] or 0)} for r in reversed(rows)]


def order_days(w, days: int = 15) -> list[dict]:
    rows = w.execute("SELECT order_date, COUNT(DISTINCT order_id), SUM(net_revenue) FROM orders_enriched "
                     "GROUP BY order_date ORDER BY order_date DESC LIMIT ?", [days]).fetchall()
    return [{"day": r[0], "orders": float(r[1] or 0), "revenue": float(r[2] or 0)} for r in reversed(rows)]


def check_stale(acc: list[dict], orders: list[dict], today: date) -> list[dict]:
    out = []
    for name, rows in (("Meta", acc), ("store", orders)):
        if not rows:
            continue
        last = rows[-1]["day"]
        age = (today - last).days
        if age >= 2:
            out.append({"type": "data_stale", "entity": name.lower(), "day": str(today),
                        "severity": "urgent" if age >= 3 else "notable", "money": 0.0,
                        "text": f"The newest {name} day in the warehouse is {last} ({age} days old). Answers and rules "
                                f"are running on old numbers until the sync catches up.",
                        "data": {"last_day": str(last), "age_days": age}})
    return out


def _quiet_store(root: Path, today: date, sig: dict) -> bool:
    """No orders is not old data: a store pull landed after yesterday ended and brought nothing newer than the
    warehouse holds (a paused brand with no orders for days would otherwise get "store data is old" every day)."""
    try:
        from datetime import timedelta
        from core.alwayson import autosync
        return autosync._store_quiet(Path(root), (today - timedelta(days=1)).isoformat(), sig["data"]["last_day"])
    except Exception:
        return False


def check_account(acc: list[dict], k: dict) -> list[dict]:
    if len(acc) < 8:
        return []
    *base, last = acc
    base = [d for d in base if d["landed"]] or base
    m_spend = _median([d["spend"] for d in base])
    out = []
    if not last["landed"]:      # Meta has the spend but not yet the purchases: no ROAS verdict on a half-loaded day
        return [{"type": "conversions_pending", "entity": "account", "day": str(last["day"]), "severity": "notable",
                 "money": 0.0, "text": f"Meta's purchase numbers for {last['day']} have not landed yet (spend "
                                       f"{_rs(last['spend'])} is in). ROAS for that day is unknown until the next sync.",
                 "data": {"spend": last["spend"]}}]
    if m_spend >= k["min_spend"] and last["spend"] > k["jump"] * m_spend:
        extra = last["spend"] - m_spend
        roas = last["value"] / last["spend"] if last["spend"] else 0.0
        m_roas = _median([d["value"] / d["spend"] for d in base if d["spend"]])
        worse = m_roas and roas < m_roas
        out.append({"type": "spend_jump", "entity": "account", "day": str(last["day"]),
                    "severity": "urgent" if worse else "notable", "money": extra,
                    "text": f"Meta spend on {last['day']} was {_rs(last['spend'])}, {last['spend'] / m_spend:.1f}x the "
                            f"14-day median of {_rs(m_spend)}; ROAS {roas:.2f} against a usual {m_roas:.2f}.",
                    "data": {"spend": last["spend"], "median_spend": m_spend, "roas": round(roas, 2),
                             "median_roas": round(m_roas, 2)}})
    if last["spend"] >= max(k["min_spend"], 0.5 * m_spend):
        roas = last["value"] / last["spend"]
        m_roas = _median([d["value"] / d["spend"] for d in base if d["spend"]])
        if m_roas and roas < k["drop"] * m_roas:
            lost = last["spend"] * (m_roas - roas)
            out.append({"type": "roas_drop", "entity": "account", "day": str(last["day"]),
                        "severity": "urgent" if roas < 0.5 * m_roas else "notable", "money": lost,
                        "text": f"Meta ROAS on {last['day']} was {roas:.2f} on {_rs(last['spend'])} spend, against a "
                                f"14-day median of {m_roas:.2f}: about {_rs(lost)} less revenue than a usual day.",
                        "data": {"roas": round(roas, 2), "median_roas": round(m_roas, 2), "spend": last["spend"]}})
    return out


def check_orders(orders: list[dict], k: dict) -> list[dict]:
    if len(orders) < 8:
        return []
    *base, last = orders
    m = _median([d["orders"] for d in base])
    if m < 10 or last["orders"] >= k["drop"] * m:
        return []
    aov = _median([d["revenue"] / d["orders"] for d in base if d["orders"]])
    lost = (m - last["orders"]) * aov
    return [{"type": "orders_drop", "entity": "store", "day": str(last["day"]),
             "severity": "urgent" if last["orders"] < 0.5 * m else "notable", "money": lost,
             "text": f"The store took {last['orders']:.0f} orders on {last['day']} against a 14-day median of {m:.0f}: "
                     f"about {_rs(lost)} of sales short.",
             "data": {"orders": last["orders"], "median_orders": m, "aov": round(aov)}}]


def check_campaigns(w, acc: list[dict], k: dict) -> list[dict]:
    if len(acc) < 8:
        return []
    base = acc[:-1]
    cpa = _median([d["spend"] / d["purchases"] for d in base if d["purchases"]])
    if not cpa or not acc[-1]["landed"]:
        return []
    floor = max(2 * cpa, k["min_spend"])
    day = acc[-1]["day"]
    rows = w.execute("SELECT entity_id, ANY_VALUE(entity_name), SUM(spend), SUM(purchases) FROM meta_daily_insights "
                     "WHERE level = 'campaign' AND date = ? GROUP BY entity_id HAVING SUM(spend) >= ? "
                     "AND COUNT(purchases) > 0 AND SUM(purchases) = 0 ORDER BY SUM(spend) DESC LIMIT 5", [day, floor]).fetchall()
    return [{"type": "spend_no_sales", "entity": str(r[0]), "day": str(day), "severity": "notable", "money": float(r[2]),
             "text": f"Campaign {r[1] or r[0]} spent {_rs(float(r[2]))} on {day} with no purchase (a typical sale "
                     f"costs {_rs(cpa)}).", "data": {"campaign_id": str(r[0]), "name": r[1], "spend": float(r[2]),
                                                    "typical_cpa": round(cpa)}} for r in rows]


def detect(root: Path, today: date | None = None, w=None) -> list[dict]:
    """Every signal the warehouse shows now. A busy or missing warehouse gives no signals (try at the next tick)."""
    today = today or date.today()
    own = w is None
    if own:
        p = Path(root) / "warehouse.duckdb"
        if not p.exists():
            return []
        from core.memory.warehouse import open_db
        try:
            w = open_db(str(p), read_only=True)
        except Exception:
            return []
    k = knobs(root)
    out: list[dict] = []
    try:
        acc = _safe(lambda: account_days(w), [])
        orders = _safe(lambda: order_days(w), [])
        out += [x for x in check_stale(acc, orders, today) if not (x["entity"] == "store" and _quiet_store(root, today, x))]
        out += check_account(acc, k)
        out += check_orders(orders, k)
        out += _safe(lambda: check_campaigns(w, acc, k), [])
    finally:
        if own:
            w.close()
    for s in out:
        s["money"] = round(float(s.get("money") or 0.0))
    return out


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        return default


def to_events(con, signals: list[dict]) -> list[int]:
    """One inbox event per new signal; a signal already raised today writes nothing."""
    ids = []
    for s in signals:
        e = store.add_event(con, "watch", f"signal:{s['type']}:{s['entity']}:{s['day']}", "signal", s)
        if e:
            ids.append(e)
    return ids
