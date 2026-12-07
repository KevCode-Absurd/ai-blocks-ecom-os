"""Signal QA: can we trust the numbers? PASS / WARN / BLOCK_SCALE, with the reasons.

    python agents/d2c-meta-media-buyer/skills/signal-qa/scripts/signal_check.py clients/brand-01
"""

from __future__ import annotations

import json
import re
import sys
from statistics import median
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace

SHARE_SWING = 15     # points of Meta's share of store orders, month on month
SOURCE_GAP = 0.10    # store DB vs owner tracker sales
EMQ_FLOOR = 6.0
DEDUPE_FLOOR = 90.0         # % of browser events matched to a server event by a shared key
CAPI_COVERAGE_GOAL = 75.0   # Meta's own goal: server events vs unique browser events
BLACKOUT_DAYS = 3           # days in a row with real spend and no purchases
SHOP_EVENTS = ("Purchase", "InitiateCheckout", "AddPaymentInfo", "AddToCart", "ViewContent")
TEST_HOST = re.compile(r"(^|[.-])(staging|stage|stg|dev|develop|test|testing|qa|uat|preview|sandbox)([.-]|$)|^localhost$|^127\.|^0\.0\.0\.0$|\.local$|\.test$|ngrok|vercel\.app$|netlify\.app$", re.I)
EXTRA_SERVER_RATIO = 1.6    # server Purchase events per browser Purchase event that means the server sends more than once


def quality_summary(raw: dict) -> dict:
    """Per web event: match quality, key coverage, server coverage, dedupe and delay, from a dataset quality answer
    (raw["quality"]["web"]) or the older summary_emq shape."""
    out = {}
    for e in (raw.get("quality") or {}).get("web") or []:
        name = e.get("event_name")
        if not name or name.startswith("__"):
            continue
        q = e.get("event_match_quality") or {}
        dd = {d.get("dedupe_key"): (d.get("overall_browser_coverage_from_dedupe_key") or {}).get("percentage")
              for d in e.get("dedupe_key_feedback") or []}
        out[name] = {
            "emq": q.get("composite_score"),
            "coverage": {k.get("identifier"): (k.get("coverage") or {}).get("percentage") for k in q.get("match_key_feedback") or []},
            "server_coverage_pct": (e.get("event_coverage") or {}).get("percentage"),
            "extra_conversions_from_capi_pct": (e.get("acr") or {}).get("percentage"),
            "dedupe_pct": min(100.0, round(sum(v for v in dd.values() if v), 2)) if dd else None,
            "dedupe_by_key": dd,
            "freshness": (e.get("data_freshness") or {}).get("upload_frequency"),
            "delayed_over_24h_pct": (e.get("event_delay") or {}).get("pct_delayed_over_24h"),
        }
    if not out:
        for k, v in (raw.get("summary_emq") or {}).items():
            if isinstance(v, dict):
                out[k.split(":")[-1]] = {"emq": v.get("emq"), "coverage": v.get("coverage", {})}
    return out


def purchase_totals(raw: dict, end: str | None = None) -> tuple:
    """(server, browser, start, end) Purchase events, from daily rows when present (cut at `end`), else 27-day totals."""
    daily = raw.get("purchase_daily_by_source")
    if daily:
        rows = [r for r in daily if not end or r["day"] <= end]
        if rows:
            return (sum(r.get("server", 0) for r in rows), sum(r.get("browser", 0) for r in rows), rows[0]["day"], rows[-1]["day"])
    tot = raw.get("summary_27d_totals", {})
    win = raw.get("event_source_totals_daily") or {}
    return (tot.get("server_by_event", {}).get("Purchase"), tot.get("browser_by_event", {}).get("Purchase"),
            str(win.get("start_time", ""))[:10], str(win.get("end_time", ""))[:10])


def test_site_purchases(raw: dict) -> dict | None:
    """Purchase events sent from test or developer sites (staging., dev., localhost...) into the live pixel.
    Needs `purchase_daily_by_host`: [{day, host, count}] from the dataset stats with aggregation=host."""
    rows = raw.get("purchase_daily_by_host") or []
    if not rows:
        return None
    total = sum(r.get("count", 0) for r in rows)
    bad = {}
    for r in rows:
        if TEST_HOST.search(str(r.get("host", ""))):
            bad[r["host"]] = bad.get(r["host"], 0) + r.get("count", 0)
    days = sorted({r["day"] for r in rows if TEST_HOST.search(str(r.get("host", "")))})
    return {"hosts": bad, "events": sum(bad.values()), "total": total, "share": round(sum(bad.values()) / total, 3) if total else 0,
            "days": len(days), "first": days[0] if days else None, "last": days[-1] if days else None}


def server_per_browser(raw: dict) -> dict | None:
    """How many server Purchase events arrive per browser one, and the day that ratio changed, from daily counts.
    A steady whole-number multiple (2.0 every day) means the server sends the same purchase more than once; a server
    count that rises and falls with the browser count means the server send is set off by the order-confirmation
    page, so orders whose page never loads send nothing from either side."""
    rows = [r for r in raw.get("purchase_daily_by_source") or [] if r.get("browser", 0) > 0]
    if len(rows) < 7:
        return None
    ratios = [r.get("server", 0) / r["browser"] for r in rows]
    s, b = sum(r.get("server", 0) for r in rows), sum(r["browser"] for r in rows)
    change, best = None, None
    for i in range(3, len(rows) - 2):  # the split where each side sits closest to its own median: the day the ratio changed
        before, after = median(ratios[:i]), median(ratios[i:])
        if after >= EXTRA_SERVER_RATIO and before < 1.3:
            err = sum(abs(x - before) for x in ratios[:i]) + sum(abs(x - after) for x in ratios[i:])
            if best is None or err < best:
                best, change = err, (rows[i]["day"], round(before, 2), round(after, 2))
    recent = ratios[-14:]
    cut = next((i for i, r in enumerate(rows) if change and r["day"] == change[0]), len(rows))
    sv = [r.get("server", 0) for r in rows]  # server vs browser x each period's own ratio, so a ratio change is not noise
    bv = [r["browser"] * ((change[1] if i < cut else change[2]) if change else 1) for i, r in enumerate(rows)]
    corr = float(pd.Series(sv).corr(pd.Series(bv))) if len(rows) > 2 else None
    return {"server": s, "browser": b, "ratio": round(s / b, 2), "recent_median": round(median(recent), 2),
            "changed_on": change[0] if change else None, "before": change[1] if change else None,
            "after": change[2] if change else None, "follows_browser": corr is not None and corr >= 0.9,
            "corr": round(corr, 2) if corr is not None else None}


def blackouts(daily: pd.DataFrame, min_spend: float) -> list[dict]:
    """Runs of BLACKOUT_DAYS+ days where ads spent at least min_spend a day and Meta recorded no purchase."""
    d = daily.sort_values("date").reset_index(drop=True)
    dark = (d.spend >= min_spend) & (d.purchases <= 0)
    runs, start = [], None
    for i, on in enumerate(list(dark) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if i - start >= BLACKOUT_DAYS:
                runs.append({"from": str(d.date[start])[:10], "to": str(d.date[i - 1])[:10], "days": i - start,
                             "spend": round(float(d.spend[start:i].sum()), 2)})
            start = None
    return runs


def events_vs_orders(ws: Workspace, raw: dict) -> dict | None:
    """Purchase events Meta received vs the store's real orders over the same days (not an estimate from monthly pace).
    The window stops at the store's last order day, so a store export older than the pixel pull is not a false gap."""
    lines_path = ws.root / "inputs" / "order_lines.csv"
    if not lines_path.exists():
        return None
    o = pd.read_csv(lines_path, usecols=["order_id", "order_ts", "status"])
    o["day"] = pd.to_datetime(o.order_ts, errors="coerce").dt.strftime("%Y-%m-%d")
    server, browser, start, end = purchase_totals(raw, o.day.max())
    if not (server and start and end):
        return None
    w = o[(o.day >= start) & (o.day <= end)].drop_duplicates("order_id")
    if w.empty:
        return None
    by_status = w.groupby("status").order_id.nunique().sort_values(ascending=False).to_dict()
    meta_purchases, meta_end = None, None
    daily = ws.meta / "insights_account_daily.csv"
    if daily.exists():
        d = pd.read_csv(daily, usecols=["date_start", "purchases"])
        d = d[(d.date_start >= start) & (d.date_start <= end)]
        meta_purchases, meta_end = int(d.purchases.sum()), (d.date_start.max() if len(d) else None)
    n = int(len(w))
    status_words = ", ".join(f"{v} {k}" for k, v in by_status.items())
    text = (f"Purchase events vs real store orders, {start} to {end}: the server sent {server} and the browser {browser}; "
            f"the store took {n} website orders ({status_words}). Meta credited ads with {meta_purchases} purchases"
            + (f" (its daily data runs to {meta_end})" if meta_end and meta_end < end else "") + ".")
    return {"text": text, "start": start, "end": end, "server_events": server, "browser_events": browser, "orders": n,
            "orders_by_status": by_status, "server_vs_orders": round(server / n, 3), "meta_purchases": meta_purchases,
            "meta_daily_to": meta_end}


def run(path: str) -> dict:
    ws = Workspace(path)
    out_dir = ws.outputs / "signal-qa"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta, meta_src = ws.meta_account_monthly()
    store = ws.csv("inputs/store_monthly.csv")
    tracker = ws.csv("inputs/business_tracker/monthly_tracker.csv")
    findings, status = [], "PASS"

    def flag(level: str, text: str, **num):
        nonlocal status
        findings.append({"level": level, "text": text, **num})
        rank = {"PASS": 0, "WARN": 1, "BLOCK_SCALE": 2}
        if rank[level] > rank[status]:
            status = level

    m = None
    if meta is not None and store is not None:
        m = meta.merge(store, on="month", how="inner")
        m["meta_order_share_pct"] = 100 * m.purchases / m.orders
        m["meta_value_share_pct"] = 100 * m.purchase_value / m.sales
        m["share_swing"] = m.meta_order_share_pct.diff().abs()
        over = m[m.purchases > m.orders * 1.02]
        if len(over):
            flag("BLOCK_SCALE", f"Meta claims more purchases than the store recorded in {len(over)} month(s)", months=over.month.tolist())
        recent = m.tail(6)
        if (recent.share_swing > SHARE_SWING).any():
            bad = recent[recent.share_swing > SHARE_SWING]
            flag("WARN", "Meta's share of store orders swung by more than 15 points", months=bad.month.tolist(),
                 shares=bad.meta_order_share_pct.round(1).tolist())
        findings.append({"level": "INFO", "text": "Meta-claimed share of store orders and sales",
                         "last_6_months": recent[["month", "meta_order_share_pct", "meta_value_share_pct"]].round(1).to_dict("records"),
                         "all_months_order_share_pct": round(100 * m.purchases.sum() / m.orders.sum(), 1)})
    daily = ws.meta_table("insights_account_daily.csv")
    if daily is not None and {"spend", "purchases"} <= set(daily.columns):
        dd = daily.assign(date=pd.to_datetime(daily.date)).groupby("date", as_index=False)[["spend", "purchases"]].sum()
        cpa = dd.spend.sum() / max(dd.purchases.sum(), 1)
        runs = blackouts(dd, min_spend=cpa / 2)
        if runs:
            flag("WARN", f"{len(runs)} stretch(es) of {BLACKOUT_DAYS}+ days where ads spent and Meta recorded no purchase "
                 "(tracking may have broken; treat those days' ROAS as unknown, not zero)", runs=runs)
        else:
            findings.append({"level": "INFO", "text": f"No tracking blackouts: no {BLACKOUT_DAYS}+ day stretch with spend and no purchases"})
    if m is not None and len(m) >= 6:
        med = m.meta_order_share_pct.median()
        low = m[m.meta_order_share_pct < med / 2]
        if len(low):
            flag("WARN", "Months where Meta's share of store orders fell below half its usual level (possible tracking loss)",
                 months=low.month.tolist(), shares=low.meta_order_share_pct.round(1).tolist(), usual=round(float(med), 1))
    if tracker is not None and meta is not None and "facebook_spend" in tracker:
        t = tracker.dropna(subset=["facebook_spend"]).merge(meta, on="month")
        if len(t):
            gap = (t.facebook_spend / t.spend - 1).abs()
            findings.append({"level": "INFO" if gap.max() < 0.02 else "WARN",
                             "text": f"Owner tracker Facebook spend vs Meta API: max gap {gap.max():.1%} over {len(t)} months"})
    if tracker is not None and store is not None:
        t = tracker.merge(store, on="month")
        if len(t):
            t["gap"] = t.total_sales / t.sales - 1
            big = t[t.gap.abs() > SOURCE_GAP]
            if len(big) > len(t) / 3:
                flag("WARN", f"Store DB and owner tracker disagree on website sales by >10% in {len(big)} of {len(t)} months "
                     f"(range {t.gap.min():+.0%} to {t.gap.max():+.0%}); confirm which one finance uses",
                     months=big.month.tolist())
    sig = ws.meta / "signal.json"
    pixel = {}
    if sig.exists():
        try:
            raw = json.loads(sig.read_text(encoding="utf-8"))
            pixel = raw if isinstance(raw, dict) else {"raw": raw}
            qs = quality_summary(raw)
            pixel_health = {k: v for k, v in qs.items() if k in SHOP_EVENTS}
            emq = {k: v.get("emq") for k, v in qs.items()}
            p_emq = emq.get("Purchase")
            if p_emq is None:
                flag("WARN", "No event match quality reported for Purchase")
            elif p_emq < EMQ_FLOOR:
                flag("BLOCK_SCALE", f"Purchase event match quality {p_emq} is below {EMQ_FLOOR}")
            else:
                findings.append({"level": "INFO", "text": f"Purchase event match quality {p_emq} (floor {EMQ_FLOOR})"})
            weak = {k: v for k, v in emq.items() if v is not None and v < EMQ_FLOOR and k in SHOP_EVENTS and k != "Purchase"}
            if weak:
                flag("WARN", "Weak match quality on events that feed retargeting and catalogue audiences: "
                     + ", ".join(f"{k} {v}" for k, v in weak.items()), events=weak)
            for name, h in pixel_health.items():
                if h.get("dedupe_pct") is not None and h["dedupe_pct"] < DEDUPE_FLOOR:
                    flag("BLOCK_SCALE" if name == "Purchase" else "WARN",
                         f"{name}: only {h['dedupe_pct']:.0f}% of browser events are matched to a server event, so Meta may "
                         "count the same action twice. Send the same event_id from the pixel and the server.")
                if h.get("server_coverage_pct") is not None and h["server_coverage_pct"] < CAPI_COVERAGE_GOAL:
                    flag("WARN", f"{name}: the server (Conversions API) sends {h['server_coverage_pct']:.0f}% of the browser's "
                         f"events, below Meta's goal of {CAPI_COVERAGE_GOAL:.0f}%")
                if (h.get("delayed_over_24h_pct") or 0) > 10:
                    flag("WARN", f"{name}: {h['delayed_over_24h_pct']:.0f}% of server events arrive more than a day late")
            p = pixel_health.get("Purchase") or {}
            if p.get("dedupe_pct") is not None:
                cov = p.get("coverage") or {}
                findings.append({"level": "INFO", "kind": "purchase_tracking",
                                 "text": f"Purchase: match quality {p.get('emq')}, {p['dedupe_pct']:.0f}% deduplicated, the server sends "
                                         f"{p.get('server_coverage_pct')}% of browser events ({p.get('freshness')}); email and phone on "
                                         f"{cov.get('email')}% of purchases, ad click id (fbc) on {cov.get('fbc')}%"})
            meta_ = (raw.get("details") or {}).get("metadata") or {}
            if meta_.get("is_active") is False:
                flag("BLOCK_SCALE", "The pixel is not active")
            pixel["health"] = pixel_health
            ts = test_site_purchases(raw)
            if ts and ts["events"]:
                flag("WARN", f"{ts['events']} Purchase events ({ts['share']:.0%} of all) came from test or developer sites "
                     f"({', '.join(f'{h} {n}' for h, n in ts['hosts'].items())}) on {ts['days']} days between {ts['first']} and "
                     f"{ts['last']}. They are not real sales but Meta learns from them. Point the staging and local sites at a "
                     "separate test pixel, or switch the pixel and Conversions API off there.", kind="test_site_purchases",
                     **{k: v for k, v in ts.items()})
            spb = server_per_browser(raw)
            if spb and spb["recent_median"] >= EXTRA_SERVER_RATIO:
                since = (f" since {spb['changed_on']} (about {spb['before']} before, {spb['after']} after)" if spb["changed_on"] else "")
                flag("WARN", f"The server sends about {spb['recent_median']:g} Purchase events for every browser Purchase{since}: "
                     f"{spb['server']} server vs {spb['browser']} browser. A steady multiple like this is one purchase sent twice "
                     "from the server, usually a second Conversions API sender (a plugin, an app or new code) added that day. "
                     "If both copies carry the same event_id Meta keeps one and reported purchases stay right; if not, Meta "
                     "counts the purchase twice. Check with one test order in Events Manager's Test Events: it should show "
                     "one browser and one server Purchase with the same event ID.", kind="server_sends_twice",
                     **{k: v for k, v in spb.items()})
            cmp = events_vs_orders(ws, raw)
            if cmp:
                findings.append({"level": "INFO", "kind": "purchase_events_vs_orders", "text": cmp["text"],
                                 **{k: v for k, v in cmp.items() if k != "text"}})
                if cmp["server_vs_orders"] > 1.2:
                    flag("WARN", f"The server sent {cmp['server_vs_orders'] - 1:.0%} more Purchase events ({cmp['server_events']}) than the store "
                         f"took orders ({cmp['orders']}) from {cmp['start']} to {cmp['end']}. Meta credited ads with "
                         f"{cmp['meta_purchases']} purchases in those days, below the store's orders, so the extra events are not "
                         "showing up as extra credited sales; they may still teach Meta from orders that never complete. Check "
                         "whether the server fires on pending or cancelled orders, or twice per order."
                         + (" The server count moves with the browser count day by day, so the server send is set off by the "
                            "order-confirmation page rather than by the order itself: an order whose page never loads sends "
                            "nothing." if spb and spb["follows_browser"] else ""),
                         kind="purchase_events_vs_orders_gap")
        except json.JSONDecodeError:
            flag("WARN", "meta/signal.json is unreadable")
    else:
        flag("WARN", "No pixel/CAPI health data (meta/signal.json missing)")

    if m is not None:
        m.to_csv(out_dir / "meta_vs_store_monthly.csv", index=False)
    result = {"status": status, "meta_source": meta_src, "findings": findings,
              "implication": ("Meta-claimed results are a floor for what Meta drove; store totals are the ceiling. "
                              "Report POAS as a range until UTM-verified order lines exist."),
              "pixel_summary_keys": list(pixel)[:12]}
    (out_dir / "signal.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
