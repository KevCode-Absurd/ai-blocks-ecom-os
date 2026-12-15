"""Signals and Log: tracking health, what Meta rewards now, ad checks and the agent's log, for one brand.

Pure and read-only: reads the brand's files (meta/signal.json from the read-only Meta connector, outputs/signal-qa,
outputs/sync, outputs/act, outputs/account-auditor, inputs/cost_edits.jsonl), the playbook cards and Meta docs sync
outputs, and the warehouse (read-only, one call). Nothing here talks to Meta, fetches the web or writes a file.

    signals(root)       tracking and attribution health: score 0-100 with its parts, problems with a fix each,
                        match quality per key event, browser vs server purchases, Meta vs store by month,
                        reconciliation, freshness, and the read-only connector calls that refresh it
    knowledge(root)     what Meta's delivery rewards now (facts from the cards, each checked against the brand's own
                        numbers: ok | watch | act), the pinned API version and the docs sync freshness
    compliance(root)    core/governance/compliance_check over every live ad: PASS / WARN / BLOCK and the flagged ads
    log(root, limit, kind)   the agent's log: ledger events, cost edits, syncs, daily runs, always-on ticks and (on ask)
                        Meta's activity log, newest first

Money is given only where it is a direct figure (Meta claiming more than the store took, spend on days tracking was
dark, spend on ads a check blocks). Estimates such as "sales lost to weak matching" are never turned into rupees.
"""

from __future__ import annotations

import importlib.util
import json
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from core.console.api import _num, _ro
from core.engine.workspace import AGENT_DIR  # the brand's pack version (core/pack/versions.py)
from core.engine import currency as _cur

REPO = Path(__file__).resolve().parents[2]
AGENT = AGENT_DIR
SIGNAL_SCRIPT = AGENT / "skills" / "signal-qa" / "scripts" / "signal_check.py"
CARD_FILES = [REPO / "knowledge" / "playbooks" / "meta" / f for f in
              ("meta_docs.jsonl", "founder.jsonl", "practitioner.jsonl", "bluesense.jsonl", "expert.jsonl")]
META_DOCS = REPO / "knowledge" / "platform" / "meta"

KEY_EVENTS = ("Purchase", "InitiateCheckout", "AddToCart", "ViewContent")
EMQ_WEIGHT = {"Purchase": 15, "InitiateCheckout": 5, "AddToCart": 5, "ViewContent": 5}
EMQ_GREAT = 8.0
EMQ_BANDS = [{"from": 0, "to": 6, "label": "Weak"}, {"from": 6, "to": 8, "label": "Good"}, {"from": 8, "to": 10, "label": "Great"}]
SEV_RANK = {"high": 0, "medium": 1, "low": 2}


# ------------------------------------------------------------------ small helpers

def _today(today) -> date:
    if isinstance(today, date):
        return today
    return date.fromisoformat(str(today)[:10]) if today else date.today()


def _json(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _jsonl(p: Path) -> list[dict]:
    out = []
    try:
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _days(a, b: date) -> int | None:
    try:
        return (b - date.fromisoformat(str(a)[:10])).days
    except (TypeError, ValueError):
        return None


def _words(s: str, n: int) -> str:
    w = str(s or "").split()
    return " ".join(w[:n]) + ("…" if len(w) > n else "")


def _rs(x) -> str:
    return f"{_cur.sym()}" + f"{round(float(x)):,}"


def _sig_mod():
    """The signal-qa skill's own helpers (quality summary, server vs browser, test sites), loaded from the pack."""
    spec = importlib.util.spec_from_file_location("signal_check", SIGNAL_SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _con(root: Path):
    if not (Path(root) / "warehouse.duckdb").exists():
        return None
    try:
        return _ro(root)
    except Exception:
        return None


def _q(con, sql: str, args=None) -> pd.DataFrame:
    if con is None:
        return pd.DataFrame()
    try:
        return con.execute(sql, args or []).df()
    except Exception:
        return pd.DataFrame()


def _last_day(con) -> str | None:
    d = _q(con, "SELECT max(date) d FROM main.meta_daily_insights")
    return str(d.d.iloc[0])[:10] if len(d) and pd.notna(d.d.iloc[0]) else None


def _live(con, level: str, last: str | None, days: int = 7) -> pd.DataFrame:
    """Entities at `level` that spent in the last `days` days of data: id, name, spend, purchases. One row per entity
    and day first (the same day appears once per attribution setting)."""
    if not last:
        return pd.DataFrame(columns=["id", "name", "spend", "purchases"])
    key = {"ad": "ad_id", "adset": "adset_id", "campaign": "campaign_id"}[level]
    return _q(con, f"""SELECT id, any_value(nm) AS "name", sum(s) AS spend, sum(p) AS purchases FROM (
                         SELECT {key} AS id, date, any_value(entity_name) AS nm, max(spend) AS s, max(purchases) AS p
                         FROM main.meta_daily_insights WHERE level = ? AND date > CAST(? AS DATE) - {int(days)}
                         GROUP BY 1, 2) GROUP BY 1 HAVING sum(s) > 0 ORDER BY spend DESC""", [level, last])


def _account_window(con, last: str | None, days: int) -> dict:
    if not last:
        return {}
    d = _q(con, f"""SELECT sum(spend) AS spend, sum(purchases) AS purchases, sum(purchase_value) AS revenue FROM main.meta_daily_insights
                    WHERE level = 'account' AND date > CAST(? AS DATE) - {int(days)}""", [last])
    return {k: _num(d[k].iloc[0], 0) for k in d.columns} if len(d) else {}


# ------------------------------------------------------------------ signals

def _band(emq):
    if emq is None:
        return None
    return next(b["label"] for b in reversed(EMQ_BANDS) if emq >= b["from"])


def _attribution(con) -> list[dict]:
    a = _q(con, """SELECT attribution_setting s, count(*) n FROM raw.meta_adsets WHERE effective_status = 'ACTIVE'
                   GROUP BY 1 ORDER BY 2 DESC""")
    words = {"7d_click": "7-day click", "1d_view": "1-day view", "1d_ev": "1-day engaged view", "1d_click": "1-day click",
             "28d_click": "28-day click", "incrementality": "Incremental"}
    out = []
    for _, r in a.iterrows():
        s = str(r.s or "")
        parts = [words.get(p, p) for p in re.findall(r"\d+d_(?:click|view|ev)|incrementality", s)]
        out.append({"setting": s, "label": " + ".join(sorted(parts, key=lambda x: ("click" not in x, x))) or s,
                    "adsets": int(r.n), "has_1d_view": "1d_view" in s})
    return out


def _refresh_calls(root: Path, dataset_id: str | None, today: date) -> list[dict]:
    """Read-only connector calls that refresh this screen. The agent runs them and saves each answer into
    meta/signal.json (dataset) or meta/incoming via core.connect.mcp_capture (totals)."""
    out = []
    if dataset_id:
        start = int(datetime.combine(today - timedelta(days=27), datetime.min.time(), tzinfo=timezone.utc).timestamp())
        base = {"dataset_id": str(dataset_id)}
        out += [
            {"tool": "ads_get_dataset_details", "args": base, "every": "daily",
             "why": "pixel active, last fired, automatic matching", "saves_to": "meta/signal.json details"},
            {"tool": "ads_get_dataset_quality", "args": {**base, "query_type": ["web"]}, "every": "weekly",
             "why": "match quality, keys, server coverage, dedupe per event", "saves_to": "meta/signal.json quality"},
            {"tool": "ads_get_dataset_stats", "args": {**base, "aggregation": "event", "event_name": "Purchase", "event_source": "SERVER_ONLY",
                                                         "granularity": "day", "start_time": str(start)}, "every": "weekly",
             "why": "server Purchase events by day", "saves_to": "meta/signal.json purchase_daily_by_source"},
            {"tool": "ads_get_dataset_stats", "args": {**base, "aggregation": "event", "event_name": "Purchase", "event_source": "WEB_ONLY",
                                                         "granularity": "day", "start_time": str(start)}, "every": "weekly",
             "why": "browser Purchase events by day", "saves_to": "meta/signal.json purchase_daily_by_source"},
            {"tool": "ads_get_dataset_stats", "args": {**base, "aggregation": "host", "event_name": "Purchase", "granularity": "day",
                                                         "start_time": str(start)}, "every": "weekly",
             "why": "which sites send Purchase (test sites)", "saves_to": "meta/signal.json purchase_daily_by_host"},
        ]
    acct = None
    try:
        import yaml
        c = yaml.safe_load((root / "connections.yaml").read_text(encoding="utf-8")) or {}
        acct = ((c.get("meta") or {}).get("account_id")) if isinstance(c, dict) else None
    except (OSError, ValueError, AttributeError):
        acct = None
    if acct:
        from core.act.reconcile import plan_items
        for it in plan_items(str(acct), today):
            out.append({"tool": it["tool"], "args": it["args"], "every": "weekly", "why": it["why"],
                        "saves_to": "outputs/sync/reconcile.json"})
    return out


def _p(pid, severity, title, money, what, how, who, source, ticket_ready=True, detail=""):
    return {"id": pid, "severity": severity, "title": _words(title, 6), "detail": detail, "money": money,
            "fix": {"what": what, "how": how, "who": who, "ticket_ready": ticket_ready}, "source": source}


def signals(root, today=None, **_) -> dict:
    root, today = Path(root), _today(today)
    raw = _json(root / "meta" / "signal.json") or {}
    qa = _json(root / "outputs" / "signal-qa" / "signal.json") or {}
    rec = (_json(root / "outputs" / "sync" / "reconcile.json") or {}).get("windows") or {}
    sync = _json(root / "outputs" / "sync" / "last_sync.json") or {}
    sm = _sig_mod()
    pulled = raw.get("pulled_at")
    src_sig = {"file": "meta/signal.json", "connector": raw.get("source"), "date": pulled}
    src_qa = {"file": "outputs/signal-qa/signal.json", "date": (sync.get("finished") or "")[:10] or None}

    # dataset (pixel) and per-event quality
    meta_ = (raw.get("details") or {}).get("metadata") or {}
    gw = (raw.get("details") or {}).get("openbridge") or {}
    dataset = {"id": raw.get("dataset_id") or meta_.get("dataset_id"), "name": meta_.get("name"), "active": meta_.get("is_active"),
               "last_fired": meta_.get("last_fired_time"), "server_last_fired": meta_.get("server_last_fired_time"),
               "automatic_matching": meta_.get("enable_automatic_matching"), "first_party_cookie": meta_.get("first_party_cookie_status"),
               "capi_gateway": gw.get("gateway_status"), "pulled_at": pulled}
    qs = sm.quality_summary(raw) if raw else {}
    events = []
    for name in KEY_EVENTS:
        e = qs.get(name) or {}
        cov = e.get("coverage") or {}
        events.append({"event": name, "emq": e.get("emq"), "band": _band(e.get("emq")),
                       "keys": {k: cov.get(k) for k in ("email", "phone", "external_id", "fbp", "fbc") if k in cov},
                       "server_coverage_pct": e.get("server_coverage_pct"), "dedupe_pct": e.get("dedupe_pct"),
                       "freshness": e.get("freshness")})
    other = [{"event": k, "emq": v.get("emq"), "band": _band(v.get("emq"))} for k, v in qs.items() if k not in KEY_EVENTS]
    purchase = qs.get("Purchase") or {}

    # browser vs server Purchase events, test sites
    srv, brw, s_from, s_to = sm.purchase_totals(raw) if raw else (None, None, None, None)
    spb = sm.server_per_browser(raw) if raw else None
    ts = sm.test_site_purchases(raw) if raw else None
    sources = {"server": srv, "browser": brw, "from": s_from, "to": s_to,
               "server_share": round(srv / (srv + brw), 3) if srv is not None and brw and (srv + brw) else None,
               "server_per_browser": spb and spb.get("recent_median"), "changed_on": spb and spb.get("changed_on")}
    finding = {f.get("kind"): f for f in qa.get("findings") or [] if f.get("kind")}
    evo = finding.get("purchase_events_vs_orders")

    # Meta vs store by month
    months = []
    try:
        m = pd.read_csv(root / "outputs" / "signal-qa" / "meta_vs_store_monthly.csv")
        for _, r in m.iterrows():
            mv, st = float(r.purchase_value or 0), float(r.sales or 0)
            months.append({"month": str(r.month), "meta_value": round(mv), "store_sales": round(st),
                           "gap_pct": round(100 * (mv / st - 1), 1) if st else None,
                           "meta_orders": _num(r.purchases, 0), "store_orders": _num(r.orders, 0),
                           "order_share_pct": _num(r.get("meta_order_share_pct"), 1),
                           "over_claim": round(mv - st) if mv > st else 0,
                           "over_claim_orders": max(0, round(float(r.purchases or 0) - float(r.orders or 0)))})
    except (OSError, ValueError, AttributeError):
        pass
    over = [x for x in months if x["over_claim"] > 0 or x["over_claim_orders"] > 0]
    swing = next((f for f in qa.get("findings") or [] if "swung" in f.get("text", "")), None)
    blackout = next((f for f in qa.get("findings") or [] if f.get("runs")), None)

    # reconciliation, freshness, attribution, money
    recon = [{"window": k, "since": v.get("since"), "until": v.get("until"), "checked": v.get("checked"), "ok": bool(v.get("ok")),
              "worst_gap_pct": max((abs(g.get("gap_pct") or 0) for g in (v.get("gaps") or {}).values()), default=None),
              "missing_days": v.get("missing_days")} for k, v in sorted(rec.items())]
    fr = ((sync.get("checks") or {}).get("freshness")) or {}
    con = _con(root)
    try:
        last = _last_day(con)
        spend30 = _account_window(con, last, 30)
        attr = _attribution(con)
    finally:
        if con is not None:
            con.close()
    freshness = {"meta_to": fr.get("meta") or last, "orders_to": fr.get("orders"), "meta_days_behind": fr.get("meta_days_behind"),
                 "signal_pulled": pulled, "signal_age_days": _days(pulled, today), "sync_finished": sync.get("finished")}

    # ---- score parts
    parts = []

    def part(pid, label, got, mx, value, status):
        parts.append({"id": pid, "label": label, "score": round(max(0.0, min(got, mx)), 1), "max": mx, "value": value, "status": status})

    if dataset["active"] is None:
        part("pixel", "Pixel firing", 0, 10, "no data", "missing")
    else:
        stale = _days(dataset["last_fired"], date.fromisoformat(pulled[:10]) if pulled else today)
        ok = dataset["active"] and stale is not None and stale <= 2
        part("pixel", "Pixel firing", 10 if ok else 4 if dataset["active"] else 0, 10,
             f"last fired {str(dataset['last_fired'] or '')[:10]}", "ok" if ok else "act")
    cov = purchase.get("server_coverage_pct")
    part("server", "Server events", 0 if cov is None else 10 * min(cov / sm.CAPI_COVERAGE_GOAL, 1), 10,
         None if cov is None else f"{cov:g}% of browser Purchases", "missing" if cov is None else "ok" if cov >= sm.CAPI_COVERAGE_GOAL else "watch")
    dd = purchase.get("dedupe_pct")
    part("dedupe", "Deduplication", 0 if dd is None else 15 * min(dd / sm.DEDUPE_FLOOR, 1), 15,
         None if dd is None else f"{dd:g}% of Purchases", "missing" if dd is None else "ok" if dd >= sm.DEDUPE_FLOOR else "act")
    emq_pts, low = 0.0, []
    for e in events:
        if e["emq"] is not None:
            emq_pts += EMQ_WEIGHT[e["event"]] * min(e["emq"] / EMQ_GREAT, 1)
            if e["emq"] < sm.EMQ_FLOOR:
                low.append(e["event"])
    part("emq", "Match quality", emq_pts, 30, f"Purchase {purchase.get('emq')}" if purchase.get("emq") is not None else "no data",
         "missing" if not qs else "act" if (purchase.get("emq") or 0) < sm.EMQ_FLOOR else "watch" if low else "ok")
    twice = bool(spb and spb["recent_median"] >= sm.EXTRA_SERVER_RATIO)
    extra = bool(evo and (evo.get("server_vs_orders") or 0) > 1.2)
    part("server_sanity", "Server count sane", 10 - 5 * twice - 5 * extra if (spb or evo) else 0, 10,
         f"{spb['recent_median']:g} server per browser" if spb else None, "missing" if not (spb or evo) else "ok" if not (twice or extra) else "act")
    tshare = (ts or {}).get("share") or 0
    part("test_sites", "Live data only", 0 if not ts else 5 if not tshare else 3 if tshare < 0.02 else 0, 5,
         f"{(ts or {}).get('events', 0)} test-site purchases" if ts else "no host data", "missing" if not ts else "ok" if not tshare else "act")
    part("meta_vs_store", "Meta vs store", 0 if over else 6 if swing else 10 if months else 0, 10,
         f"{len(over)} month(s) Meta over store" if over else "Meta under store" if months else "no data",
         "missing" if not months else "act" if over else "watch" if swing else "ok")
    part("reconcile", "Totals reconcile", 5 * sum(r["ok"] for r in recon) / len(recon) if recon else 0, 5,
         f"{sum(r['ok'] for r in recon)} of {len(recon)} windows" if recon else "not run", "missing" if not recon else "ok" if all(r["ok"] for r in recon) else "act")
    age, behind = freshness["signal_age_days"], freshness["meta_days_behind"]
    fresh = (2.5 if age is not None and age <= 7 else 0) + (2.5 if behind is not None and behind <= 2 else 0)
    part("freshness", "Data freshness", fresh, 5, f"tracking pulled {age} day(s) ago" if age is not None else "never pulled",
         "ok" if fresh == 5 else "watch" if fresh else "act")
    score = round(sum(p["score"] for p in parts))

    # ---- problems, each with its fix
    probs = []
    if dataset["active"] is False:
        probs.append(_p("pixel_inactive", "high", "Pixel is switched off", None, "Switch the pixel back on and confirm events arrive.",
                        ["Events Manager > Data sources > the pixel: check it is active and the site code is installed.",
                         "Place one test order; it should show in Test Events within minutes."], "developer", src_sig))
    elif parts[0]["status"] == "act" and dataset["active"]:
        probs.append(_p("pixel_stale", "high", "Pixel has stopped firing", None, "Find why the site stopped sending events.",
                        ["Check the theme or tag manager change made on the last firing day.",
                         "Open the site with Meta Pixel Helper; PageView should fire on every page."], "developer", src_sig,
                        detail=f"Last fired {dataset['last_fired']}."))
    if twice:
        probs.append(_p("server_sends_twice", "high", "Server sends each purchase twice", None,
                        "Keep one server sender for Purchase, with the pixel's event_id.",
                        [f"List every Conversions API sender (store app, plugin, server tag, custom code) and what changed on {spb.get('changed_on') or 'the day the ratio jumped'}.",
                         "Switch off the extra sender, or make both send the same event_id as the pixel.",
                         "Place one test order: Test Events should show one browser and one server Purchase with the same event ID.",
                         "The agent re-reads dataset stats a week later; the ratio should be about 1."],
                        "developer", src_sig, detail=f"{spb['server']} server vs {spb['browser']} browser Purchase events "
                                                     f"({spb['recent_median']:g} per browser event)."))
    if extra:
        probs.append(_p("server_fires_unpaid", "medium", "Server counts orders that never complete", None,
                        "Send the server Purchase only once an order is confirmed.",
                        ["Move the server Purchase trigger from the thank-you page to the store's paid or confirmed order event.",
                         "Skip pending, cancelled and failed orders; send one event per order_id.",
                         "The agent compares server Purchases with store orders again after a week."],
                        "developer", {"file": "outputs/signal-qa/signal.json", "date": src_qa["date"]},
                        detail=f"{evo['server_events']} server Purchases vs {evo['orders']} store orders, {evo['start']} to {evo['end']}."))
    if ts and ts.get("events"):
        hosts = ", ".join(f"{h} {n}" for h, n in (ts.get("hosts") or {}).items())
        probs.append(_p("test_site_purchases", "medium" if tshare >= 0.02 else "low", "Test sites send live purchases", None,
                        "Stop staging and local sites sending into the live pixel.",
                        ["Give staging and local sites their own test pixel, or switch the pixel and Conversions API off there.",
                         "Events Manager > Settings > Traffic permissions: allow only the live store domain.",
                         "The agent re-checks Purchase events by host next week; test hosts should be zero."],
                        "developer", src_sig, detail=f"{ts['events']} of {ts['total']} Purchase events ({tshare:.0%}): {hosts}."))
    for e in events:
        if e["dedupe_pct"] is not None and e["dedupe_pct"] < sm.DEDUPE_FLOOR:
            probs.append(_p(f"dedupe_{e['event']}", "high" if e["event"] == "Purchase" else "medium", f"{e['event']} may count twice", None,
                            f"Send the same event_id with {e['event']} from pixel and server.",
                            ["Generate one event_id per action in the browser and pass it to the server call.",
                             "Test Events should mark the server copy as deduplicated."], "developer", src_sig,
                            detail=f"{e['dedupe_pct']:g}% of browser {e['event']} events matched to a server event."))
        if e["server_coverage_pct"] is not None and e["server_coverage_pct"] < sm.CAPI_COVERAGE_GOAL:
            probs.append(_p(f"coverage_{e['event']}", "medium" if e["event"] == "Purchase" else "low", f"Server misses {e['event']} events", None,
                            f"Send {e['event']} from the server too.",
                            [f"Add {e['event']} to the Conversions API sender, with the pixel's event_id.",
                             "Meta's goal is server events for at least 75% of browser events."], "developer", src_sig,
                            detail=f"Server sends {e['server_coverage_pct']:g}% of browser {e['event']} events."))
    for e in events:
        if e["emq"] is not None and e["emq"] < sm.EMQ_FLOOR:
            k = e["keys"]
            missing = [n for n in ("email", "phone", "external_id", "fbp", "fbc") if (k.get(n) or 0) < 50]
            probs.append(_p(f"emq_{e['event']}", "high" if e["event"] == "Purchase" else "medium", f"{e['event']} match quality is weak", None,
                            f"Send more customer keys with {e['event']}.",
                            [f"Add to the {e['event']} event: " + (", ".join(missing) or "email, phone and external_id") + " (hashed).",
                             "Pass the _fbp and _fbc cookies from the browser to the server call.",
                             "Keep automatic advanced matching on in the pixel settings."],
                            "developer", src_sig, detail=f"Match quality {e['emq']:g} of 10 (weak below {sm.EMQ_FLOOR:g})."))
    if over:
        money = sum(x["over_claim"] for x in over)
        probs.append(_p("meta_over_claims", "high", "Meta claims more than store", money or None,
                        "Judge those months on store sales, then find the double count.",
                        ["The agent reports those months on store numbers, not Meta's.",
                         "Check deduplication and the attribution window for those months."], "agent",
                        {"file": "outputs/signal-qa/meta_vs_store_monthly.csv", "date": src_qa["date"]},
                        detail=", ".join(x["month"] for x in over)))
    if blackout:
        runs = blackout.get("runs") or []
        probs.append(_p("tracking_blackout", "high", "Days with spend, no purchases", round(sum(r.get("spend", 0) for r in runs)) or None,
                        "Treat those days as unknown, and find what broke.",
                        ["Check site or checkout changes on those days.", "The agent leaves those days out of ROAS judgements."], "agent",
                        {"file": "outputs/signal-qa/signal.json", "date": src_qa["date"]},
                        detail="; ".join(f"{r['from']} to {r['to']}" for r in runs)))
    if swing:
        probs.append(_p("share_swing", "low", "Meta's share of orders jumps", None, "Check for tracking changes in the swing months.",
                        ["Owner: confirm whether the site, checkout or tracking changed in those months.",
                         "The agent re-checks after each tracking fix."], "owner",
                        {"file": "outputs/signal-qa/signal.json", "date": src_qa["date"]},
                        detail="Months: " + ", ".join(swing.get("months") or []), ticket_ready=False))
    view = sum(a["adsets"] for a in attr if a["has_1d_view"])
    if view:
        probs.append(_p("one_day_view", "low", "Results include 1-day view credit", None,
                        "Decide on 7-day click; keep 1-day view as a column only.",
                        ["The agent reports profit on the 7-day click column.",
                         "Owner: new launches can use 7-day click plus 1-day engaged view (an ad set change, so ask first)."],
                        "owner", {"file": "warehouse raw.meta_adsets", "date": freshness["meta_to"]},
                        detail=f"{view} of {sum(a['adsets'] for a in attr)} live ad sets count 1-day view."))
    bad = [r for r in recon if not r["ok"]]
    if bad:
        probs.append(_p("reconcile_gap", "medium", "Stored totals differ from Meta", None, "Re-pull the windows that differ.",
                        ["The agent queues the windows for a re-pull with the next sync.", "Re-check the totals after the pull."], "agent",
                        {"file": "outputs/sync/reconcile.json", "date": bad[0].get("checked")}, detail=", ".join(r["window"] for r in bad)))
    if not raw:
        probs.append(_p("no_tracking_data", "high", "No pixel or server data", None, "Pull the dataset details, quality and stats.",
                        ["The agent runs the read-only connector calls listed under refresh."], "agent", {"file": "meta/signal.json", "date": None}))
    elif age is not None and age > 7:
        probs.append(_p("tracking_data_stale", "medium", "Tracking data is out of date", None, "Refresh with the read-only calls.",
                        ["The agent runs the calls listed under refresh and re-runs signal QA."], "agent", src_sig,
                        detail=f"Pulled {age} days ago."))
    probs.sort(key=lambda p: (SEV_RANK[p["severity"]], -(p["money"] or 0)))

    return {"brand": root.name, "as_of": freshness["meta_to"], "status": qa.get("status"), "score": score, "parts": parts,
            "problems": probs, "dataset": dataset, "events": events, "other_events": other, "emq_bands": EMQ_BANDS,
            "emq_floor": sm.EMQ_FLOOR, "sources": sources, "test_sites": ts, "events_vs_orders": evo and {k: v for k, v in evo.items() if k != "text"},
            "months": months, "attribution": attr, "reconcile": recon, "freshness": freshness,
            "money": {"spend_30d": spend30.get("spend"), "over_claim": sum(x["over_claim"] for x in over),
                      "blackout_spend": sum(r.get("spend", 0) for r in (blackout or {}).get("runs") or []) or 0},
            "refresh": _refresh_calls(root, dataset["id"], today)}


# ------------------------------------------------------------------ knowledge: what Meta rewards now

def _cards() -> dict:
    out = {}
    for f in CARD_FILES:
        for c in _jsonl(f):
            if c.get("id"):
                out[c["id"]] = c
    return out


def _cite(cards: dict, ids: list[str], today: date) -> dict:
    """The strongest card of `ids` (authority tier 1 first), with its source and how long since it was checked."""
    have = [cards[i] for i in ids if i in cards]
    if not have:
        return {"cards": [], "source": None, "date": None, "freshness_days": None}
    c = sorted(have, key=lambda x: x.get("authority_tier") or 9)[0]
    d = c.get("checked") or c.get("published")
    s = c.get("source") or {}
    return {"cards": [x["id"] for x in have], "card": c["id"], "card_title": c.get("title"),
            "source": s.get("title") or s.get("kind"), "source_kind": s.get("kind"), "url": s.get("url"),
            "authority_tier": c.get("authority_tier"), "date": d, "freshness_days": _days(d, today)}


def knowledge(root, today=None, **_) -> dict:
    root, today = Path(root), _today(today)
    cards = _cards()
    run = _json(root / "outputs" / "act" / "daily_run.json") or {}
    struct = (run.get("steps") or {}).get("structure") or {}
    div, cons = struct.get("diversity") or {}, struct.get("consolidation") or {}
    audit = _json(root / "outputs" / "account-auditor" / "audit.json") or {}
    rep = _json(META_DOCS / "sync_report.json") or {}
    sig = signals(root, today)
    from core.act import launch_defaults
    preset = launch_defaults.load(root)

    con = _con(root)
    try:
        last = _last_day(con)
        ads = _live(con, "ad", last)
        adsets = _live(con, "adset", last)
        week = _account_window(con, last, 7)
        ids = [str(x) for x in ads.id] if len(ads) else []
        cr = _q(con, "SELECT ad_id, format, primary_text, image_url, video_ids, destination_url FROM main.meta_creatives "
                     "WHERE ad_id IN (SELECT unnest(?::VARCHAR[]))", [ids]) if ids else pd.DataFrame()
        rs = _q(con, "SELECT placements_mode, advantage_audience, detailed_targeting, n_custom_audiences, conversion_event, objective "
                     "FROM raw.meta_adsets WHERE effective_status = 'ACTIVE'")
        camp = _q(con, "SELECT objective, smart_promotion_type FROM raw.meta_campaigns WHERE effective_status = 'ACTIVE'")
        new30 = _q(con, """SELECT count(*) n FROM (SELECT ad_id, min(date) d FROM main.meta_daily_insights WHERE level = 'ad' AND spend > 0
                           GROUP BY 1) WHERE d > CAST(? AS DATE) - 30""", [last]) if last else pd.DataFrame()
    finally:
        if con is not None:
            con.close()

    facts = []

    def fact(fid, text, why, card_ids, brand_check, status, value=None, rule=None):
        facts.append({"id": fid, "fact": _words(text, 12), "why": _words(why, 12), **_cite(cards, card_ids, today),
                      "brand_check": brand_check, "brand_value": value, "status": status, "rule": rule})

    # creative diversity
    n_live = div.get("live_ads") or len(ads)
    angles = sum(1 for v in (div.get("angles_live") or {}).values() if v)
    dups = len(div.get("near_duplicates") or [])
    if not div and len(cr):
        dups = int(len(cr) - cr.primary_text.fillna("").nunique())
    fmts = div.get("formats") or (cr.format.value_counts().to_dict() if len(cr) else {})
    fact("creative_diversity", "Near-identical ads are grouped; only new concepts reach new people.",
         "Look-alike ads compete for the same buyers.", ["MB-BS-0254", "MB-EO-0105", "MB-BS-0267"],
         f"{angles} angles, {len(fmts)} formats across {n_live} live ads; {dups} near-duplicate groups",
         "act" if dups >= 3 or (n_live and angles < 3) else "watch" if dups else "ok", {"angles": angles, "near_duplicates": dups, "live_ads": n_live})
    # consolidation
    n_sets = len(adsets) or cons.get("live_campaigns")
    per = (week.get("purchases") or 0) / n_sets if n_sets else None
    fact("consolidation", "Ad sets learn best near 50 purchases a week each.",
         "Below that Meta optimises on clicks, not buyers.", ["MB-BS-0172", "MB-EO-0038", "MB-BS-0088"],
         f"{n_sets} ad sets spent this week for {round(week.get('purchases') or 0)} purchases ({per:.1f} each)" if per is not None else "no live ad sets",
         "ok" if per and per >= 50 else "watch" if n_sets and n_sets <= 2 else "act" if n_sets else "watch",
         {"adsets": n_sets, "purchases_per_adset_week": round(per, 1) if per is not None else None})
    # placements
    open_n = int(rs.placements_mode.astype(str).str.startswith("advantage_plus").sum()) if len(rs) else 0
    weak = [p for p in (run.get("steps") or {}).get("placements") or [] if not p.get("already_excluded")]
    fact("placements", "Open placements let delivery find the cheapest buyers.", "Judge cuts on tests, not placement breakdowns.",
         ["MB-EO-0051", "MB-EO-0037", "MB-BS-0087"],
         f"{open_n} of {len(rs)} switched-on ad sets on all placements; {len(weak)} weak placement still in use" if len(rs) else "no live ad set data",
         "watch" if weak else "ok", {"open": open_n, "adsets": len(rs), "weak_live": [p["placement"] for p in weak]})
    # broad audiences
    broad = int((pd.to_numeric(rs.advantage_audience, errors="coerce") == 1).sum()) if len(rs) else 0
    fact("broad_targeting", "Broad audiences win; only exclusions, age, location and language bind.",
         "Interests are suggestions; creative does the targeting.", ["MB-EO-0089", "MB-BS-0185"],
         f"{broad} of {len(rs)} switched-on ad sets on Advantage+ audience" if len(rs) else "no live ad set data",
         "ok" if len(rs) and broad == len(rs) else "watch", {"broad": broad, "adsets": len(rs)})
    # signal quality
    ev = {e["event"]: e for e in sig["events"]}
    p_emq = (ev.get("Purchase") or {}).get("emq")
    worst = min((e for e in sig["events"] if e["emq"] is not None), key=lambda e: e["emq"], default=None)
    fact("signal_quality", "Meta bids on the purchases it sees; match quality steers delivery.",
         "Missed buyers make good ads look worse.", ["MB-EO-0001", "MB-BS-0001"],
         (f"Purchase match quality {p_emq:g} vs {EMQ_GREAT:g}+; weakest {worst['event']} {worst['emq']:g}" if p_emq is not None and worst
          else "no match quality data"),
         "missing" if p_emq is None else "act" if p_emq < 6 else "watch" if worst and worst["emq"] < 6 else "ok",
         {"purchase_emq": p_emq, "weakest": worst and worst["event"]}, rule="R6")
    # one purchase, one event
    spb = sig["sources"].get("server_per_browser")
    dd = (ev.get("Purchase") or {}).get("dedupe_pct")
    fact("dedupe", "Pixel and server must share one event_id per purchase.", "Double counts teach Meta from phantom buyers.",
         ["MB-EO-0004"], f"Purchase dedupe {dd:g}%; server sends {spb:g} per browser purchase" if dd is not None and spb else
         f"Purchase dedupe {dd:g}%" if dd is not None else "no dedupe data",
         "missing" if dd is None else "act" if dd < 90 or (spb or 0) >= 1.6 else "ok", {"dedupe_pct": dd, "server_per_browser": spb}, rule="R6")
    # attribution
    attr = sig["attribution"]
    v1 = sum(a["adsets"] for a in attr if a["has_1d_view"])
    fact("attribution", "Decide on 7-day click; 1-day view inflates Meta's credit.", "View credit tracks real sales worst.",
         ["MB-EO-0012", "MB-BS-0011", "MB-EO-0236"],
         f"{v1} of {sum(a['adsets'] for a in attr)} live ad sets count 1-day view" if attr else "no live ad set data",
         "watch" if v1 else "ok" if attr else "missing", {"with_1d_view": v1}, rule="R19")
    # creative extras
    on = preset.get("creative_enhancements", {}).get("turned_on") or []
    fact("creative_extras", "Automatic creative extras hide which creative actually works.", "Meta switches them back on silently.",
         ["MB-EO-0236", "MB-BS-0339"], f"Launch preset: {len(on)} extras on; read-back checks each launch",
         "ok" if not on else "watch", {"turned_on": on}, rule="R27")
    # creative volume
    nn = int(new30.n.iloc[0]) if len(new30) else None
    fact("creative_volume", "Keep 10+ live ads and a steady flow of new concepts.", "Fresh concepts find new pockets of buyers.",
         ["MB-BS-0350", "MB-BS-0347"], f"{n_live} live ads; {nn} new ads started spending in 30 days" if nn is not None else f"{n_live} live ads",
         "ok" if n_live >= 10 and (nn or 0) >= 4 else "watch" if n_live >= 10 else "act", {"live_ads": n_live, "new_30d": nn})
    # fatigue
    fat = next((c for c in audit.get("checks") or [] if c.get("check") == "fatigue"), None)
    fact("fatigue", "Ads fade; new hooks on proven ads revive them.", "Plan refreshes before click rates fall.",
         ["MB-EO-0179", "MB-BS-0365"], fat["finding"] if fat else "no fatigue read yet", "watch" if fat else "missing")
    # objective
    sales = int((camp.objective == "OUTCOME_SALES").sum()) if len(camp) else 0
    purch = int((rs.conversion_event.astype(str).str.upper() == "PURCHASE").sum()) if len(rs) else 0
    fact("objective", "Sales campaigns optimised for purchases, not clicks or carts.", "Delivery buys exactly the action you ask for.",
         ["MB-FR-0001"], f"{sales} of {len(camp)} live campaigns on Sales; {purch} of {len(rs)} ad sets optimise Purchase" if len(camp) else "no live campaign data",
         "ok" if len(camp) and sales == len(camp) and purch == len(rs) else "watch" if len(camp) else "missing")
    # landing match
    if len(cr):
        path = cr.destination_url.fillna("").str.replace(r"^https?://[^/]+", "", regex=True).str.split("?").str[0]
        home = int(path.isin(["", "/"]).sum())
        fact("landing_match", "The page must repeat the ad's promise.", "A generic home page loses buyers the ad won.",
             ["MB-EO-0206", "MB-EO-0207", "MB-BS-0422"], f"{home} of {len(cr)} live ads land on the home page",
             "act" if home > len(cr) / 2 else "watch" if home else "ok", {"home": home, "ads": len(cr)})
    # Advantage+ shopping folded into Sales
    asc = int(camp.smart_promotion_type.astype(str).str.contains("AUTOMATED_SHOPPING").sum()) if len(camp) else 0
    fact("asc_deprecated", "Meta retired Advantage+ Shopping campaigns into Sales campaigns.", "Old campaign types stop working on new API versions.",
         ["MB-MD-1011"], f"{asc} live campaigns on the old shopping type" if len(camp) else "no live campaign data",
         "act" if asc else "ok" if len(camp) else "missing", rule="R21")
    # Explore placement retired
    ig = preset.get("placements", {}).get("instagram_positions") or []
    exp = [x for x in ig if str(x).startswith("explore")]
    fact("explore_retired", "Meta's v26.0 removes the Explore ad placement.", "Launches naming it fail after the version move.",
         ["MB-MD-1006"], f"Launch preset still lists {', '.join(exp)}" if exp else "Launch preset has no Explore placement",
         "watch" if exp else "ok", rule="R21")

    pin = rep.get("pin") or {}
    api = {"pinned": pin.get("pinned"), "newest": pin.get("newest"), "status": pin.get("status"), "expires": pin.get("expires"),
           "reason": pin.get("reason")}
    av = _json(META_DOCS / "api_versions.json") or {}
    graph = av.get("graph") or []
    if graph:
        api["newest_graph"] = graph[0].get("version")
    docs = {"last_sync": rep.get("date"), "age_days": _days(rep.get("date"), today), "articles": rep.get("articles"),
            "rules": rep.get("rules"), "rules_needing_review": rep.get("rules_needing_review") or [],
            "articles_changed": rep.get("articles_changed") or [], "cards": rep.get("cards"), "errors": rep.get("errors") or []}
    fact("api_version", "The pinned Marketing API version must still be live.", "An expired version renames fields without warning.",
         ["MB-MD-0001"], f"Pinned {api['pinned']} ({api['status']}); newest {api.get('newest_graph') or api['newest']}" if api["pinned"] else "no docs sync yet",
         {"OK": "ok", "WARN": "watch", "BLOCK": "act"}.get(api["status"], "missing"), rule="R21")
    fact("policy_current", "Ad checks follow Meta's current advertising standards.", "Policy text changes; stale rules miss new bans.",
         ["MB-MD-0002", "MB-MD-0009"], f"{docs['rules']} policy rules, {len(docs['rules_needing_review'])} need review; synced {docs['age_days']} day(s) ago"
         if docs["last_sync"] else "no docs sync yet",
         "missing" if not docs["last_sync"] else "act" if docs["rules_needing_review"] else "watch" if (docs["age_days"] or 0) > 30 else "ok", rule="R22")

    order = {"act": 0, "watch": 1, "missing": 2, "ok": 3}
    facts.sort(key=lambda f: order.get(f["status"], 9))
    counts = {k: sum(1 for f in facts if f["status"] == k) for k in ("ok", "watch", "act", "missing")}
    return {"brand": root.name, "as_of": last, "facts": facts, "counts": counts, "api": api, "docs": docs,
            "cards_loaded": len(cards)}


# ------------------------------------------------------------------ compliance over live ads

def _plain(t) -> str:
    """NFKC folds styled letters (𝗕𝗼𝗹𝗱 unicode) back to plain text so the checks can read them."""
    return unicodedata.normalize("NFKC", str(t)) if t is not None and not (isinstance(t, float) and pd.isna(t)) else ""


def compliance(root, today=None, **_) -> dict:
    from core.governance import compliance_check as cc
    root = Path(root)
    brain = _json(root / "brand_brain.json") or {}
    cal_p = root / "inputs" / "sales_calendar.csv"
    cal = pd.read_csv(cal_p) if cal_p.exists() else None
    con = _con(root)
    try:
        last = _last_day(con)
        live = _live(con, "ad", last)
        ids = [str(x) for x in live.id] if len(live) else []
        cr = _q(con, "SELECT ad_id, ad_name, campaign_name, format, primary_text, headline, description, destination_url, thumbnail_url, image_url "
                     "FROM main.meta_creatives WHERE ad_id IN (SELECT unnest(?::VARCHAR[]))", [ids]) if ids else pd.DataFrame()
    finally:
        if con is not None:
            con.close()
    day = _today(today or last)
    spend = {str(r.id): float(r.spend) for r in live.itertuples()} if len(live) else {}
    ads, counts = [], {"PASS": 0, "WARN": 0, "BLOCK": 0}
    for r in cr.itertuples() if len(cr) else []:
        ad = {f: _plain(getattr(r, f)) for f in ("primary_text", "headline", "description")}
        ad["landing_url"] = _plain(r.destination_url)
        ad["run_start"] = str(day)
        res = cc.check(ad, brain, cal, "approve", day)
        counts[res["verdict"]] += 1
        ads.append({"ad_id": str(r.ad_id), "ad_name": r.ad_name, "campaign": r.campaign_name, "format": r.format,
                    "verdict": res["verdict"], "spend_7d": round(spend.get(str(r.ad_id), 0)),
                    "headline": ad["headline"], "text": _words(ad["primary_text"], 40), "landing_url": ad["landing_url"],
                    "thumbnail": _plain(r.thumbnail_url) or _plain(r.image_url) or None,
                    "findings": [{k: f.get(k) for k in ("check", "status", "field", "reason", "rewrite", "match", "source")}
                                 for f in res["findings"]]})
    rank = {"BLOCK": 0, "WARN": 1, "PASS": 2}
    ads.sort(key=lambda a: (rank[a["verdict"]], -a["spend_7d"]))
    reasons: dict = {}
    for a in ads:
        for k in {(f["status"], f["check"]) for f in a["findings"]}:     # ads, not findings: one ad can trip a check twice
            reasons[k] = reasons.get(k, 0) + 1
    return {"brand": root.name, "as_of": last, "checked_for": str(day), "live_ads": len(live), "checked": len(ads),
            "no_copy": len(live) - len(ads), "counts": counts,
            "money": {"spend_7d_block": sum(a["spend_7d"] for a in ads if a["verdict"] == "BLOCK"),
                      "spend_7d_warn": sum(a["spend_7d"] for a in ads if a["verdict"] == "WARN")},
            "top_reasons": [{"status": s, "check": c, "ads": n} for (s, c), n in sorted(reasons.items(), key=lambda x: (rank[x[0][0]], -x[1]))],
            "flagged": [a for a in ads if a["verdict"] != "PASS"], "passed": [a for a in ads if a["verdict"] == "PASS"],
            "source": {"checker": "core/governance/compliance_check.py", "rules": "core/governance/meta_policy_rules.yaml",
                       "live": "spent in the last 7 days (meta_daily_insights, level ad)"}}


# ------------------------------------------------------------------ the agent's log

ACTION_WORD = {"pause": "pause", "kill": "pause", "restart": "restart", "budget": "budget change", "scale": "scale up",
               "reduce": "budget cut", "launch_test": "test", "launch": "launch", "duplicate_draft": "draft copy",
               "refresh_creative": "new creative", "placements": "placement change", "bid_strategy": "bid change"}
KINDS = ("approval", "rejection", "proposal", "check", "autonomy", "rule", "outcome", "executed", "run", "cost_edit", "sync", "daily_run",
         "tick", "meta_change")


def _local(ts) -> str:
    """Ledger times are UTC; show them in this computer's time like the other files."""
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert(datetime.now().astimezone().tzinfo).tz_localize(None).isoformat(timespec="seconds")


def _who(actor: str | None) -> str:
    a = str(actor or "")
    # a person with a console link acts under their email (core/console/access.py): a person, not the agent
    return "owner" if a == "owner" or a.startswith("owner") or "@" in a else "autonomy" if a == "autonomy" else "agent"


def _ledger(root: Path) -> list[dict]:
    con = _con(root)
    try:
        d = _q(con, "SELECT seq, ticket_id, event_type, skill, actor, CAST(payload AS VARCHAR) payload, created_at FROM main.decision_ledger ORDER BY seq")
    finally:
        if con is not None:
            con.close()
    if d.empty:
        return []
    rows = [dict(r._asdict()) for r in d.itertuples(index=False)]
    for r in rows:
        try:
            r["p"] = json.loads(r["payload"] or "{}")
        except ValueError:
            r["p"] = {}
    proposals = {r["ticket_id"]: r["p"] for r in rows if r["event_type"] == "proposed"}
    out, runs = [], {}
    for r in rows:
        p, et, tid, at = r["p"], r["event_type"], r["ticket_id"], _local(r["created_at"])
        prop = proposals.get(tid) or {}
        gp = _num(prop.get("gp_at_stake_per_month") or (prop.get("evidence") or {}).get("gp_at_stake_per_month"), 0)
        skill = r["skill"] if isinstance(r["skill"], str) else None
        e = {"at": at, "who": _who(r["actor"]), "actor": r["actor"], "ticket_id": tid, "skill": skill, "money": None, "seq": int(r["seq"])}
        if et == "proposed":
            word = ACTION_WORD.get(p.get("action"), str(p.get("action") or "change").replace("_", " "))
            out.append({**e, "kind": "proposal", "title": _words(f"Proposed {word}: {p.get('entity_name') or ''}", 8),
                        "detail": p.get("decision_rule") or p.get("entity_name") or "", "money": gp, "confidence": p.get("confidence")})
        elif et in ("validated", "blocked"):
            checks = p.get("checks") or []
            blk = [c for c in checks if c.get("status") == "BLOCK"]
            title = "Rules check passed" if et == "validated" and not blk else "Blocked by " + ", ".join(c["rule"].split()[0] for c in blk)
            out.append({**e, "kind": "check", "title": _words(title, 8), "status": "BLOCK" if blk or et == "blocked" else p.get("verdict") or "PASS",
                        "detail": "; ".join(c.get("reason", "") for c in blk) or f"{sum(c.get('status') == 'PASS' for c in checks)} rules passed"})
        elif et in ("approved", "rejected"):
            word = ACTION_WORD.get(prop.get("action"), "change")
            if p.get("source") == "owner_control":   # the owner's Pause / Turn on on the Ads screen (core/console/controls.py)
                word = ("pause" if p.get("action") == "pause" else "turn on") + f" {p.get('entity_name') or ''}"
            out.append({**e, "kind": "approval" if et == "approved" else "rejection",
                        "title": _words(("Approved " if et == "approved" else "Rejected ") + word + ("" if p.get("source") == "owner_control" else f" {tid}"), 8),
                        "detail": p.get("why") or p.get("standing_approval") or "", "channel": p.get("channel"), "money": gp})
        elif et in ("executed", "rolled_back"):
            out.append({**e, "kind": "executed", "title": _words(("Rolled back " if et == "rolled_back" else "Sent to Meta: ") + tid, 8),
                        "detail": p.get("kind") or p.get("route") or "", "money": gp})
        elif et == "outcome":
            gpv = _num(p.get("gross_profit") or p.get("gp_actual"), 0)
            out.append({**e, "kind": "outcome", "title": _words(f"Outcome {p.get('kind') or ''} {tid}", 8),
                        "detail": ", ".join(f"{k} {v}" for k, v in p.items() if k not in ("kind",) and not isinstance(v, (dict, list)))[:300],
                        "money": gpv})
        elif p.get("kind") == "control_mode_set":
            out.append({**e, "kind": "autonomy", "title": _words(f"Control mode set to {p.get('control_mode')}", 8), "detail": p.get("why") or ""})
        elif p.get("kind") == "autonomy_set":
            out.append({**e, "kind": "autonomy", "title": _words(f"{str(p.get('action')).replace('_', ' ').capitalize()} set to {p.get('mode')}", 8),
                        "detail": p.get("why") or "", "limits": p.get("limits")})
        elif p.get("kind") in ("rule_tuning_adopted", "rule_adopted", "founder_rule_added"):
            out.append({**e, "kind": "rule", "title": _words(f"Rule adopted: {p.get('rule') or p.get('title') or ''}", 8),
                        "detail": p.get("why") or "", "knobs": p.get("knobs")})
        elif p.get("kind") == "queued":
            out.append({**e, "kind": "executed", "title": _words(f"Queued for Meta: {tid}", 8), "detail": f"{p.get('calls')} connector call(s)"})
        elif p.get("kind") == "owner_control":   # the executor's result for an owner change: dry run, waiting, not sent
            out.append({**e, "kind": "executed", "title": _words((lambda t: t[:1].upper() + t[1:])(str(p.get("result") or "Owner change")), 10),
                        "detail": f"{tid} · {p.get('status')}", "status": p.get("status")})
        else:   # run notes: one entry per run, however many skills wrote into it
            g = runs.get(tid)
            if g is None:
                g = runs[tid] = {**e, "kind": "run", "title": _words(f"Agent run: {tid.split('-')[0].replace('_', ' ')}", 8), "skills": set(),
                                 "errors": 0, "actions": 0, "detail": ""}
                out.append(g)
            g["at"] = max(g["at"], at)
            if isinstance(r["skill"], str) and r["skill"]:
                g["skills"].add(r["skill"])
            g["errors"] += int(p.get("errors") or 0)
            g["actions"] += int(p.get("actions") or 0)
    for g in runs.values():
        sk = sorted(g.pop("skills"))
        g["detail"] = f"{len(sk)} skills" + (f", {g['actions']} steps, {g['errors']} errors" if g["actions"] else "") + (": " + ", ".join(sk) if sk else "")
        g["skills"] = sk
    return out


def _cost_edits(root: Path) -> list[dict]:
    out = []
    for x in _jsonl(root / "inputs" / "cost_edits.jsonl"):
        w = x.get("what")
        if w == "sku_cost":
            t = f"SKU {x.get('sku')} cost {_rs(x['old']) if x.get('old') is not None else '?'} → {_rs(x['new'])}"
        elif w == "assumption":
            t = f"{str(x.get('key')).replace('_', ' ')}: {x.get('old')} → {x.get('new')}"
        elif w == "enhancement":
            t = f"Creative extra {x.get('name')} {'on' if x.get('on') else 'off'}"
        else:
            t = f"Edit: {w}"
        out.append({"at": str(x.get("at")), "who": _who(x.get("by")), "actor": x.get("by"), "kind": "cost_edit", "title": _words(t, 8),
                    "detail": (f"From {x.get('from')}" if x.get("from") else "") + (" (restated history)" if x.get("restate") else "")
                              + (f". {x['why']}" if x.get("why") else ""), "money": None})
    return out


def _syncs(root: Path) -> list[dict]:
    out = []
    for x in _jsonl(root / "outputs" / "sync" / "sync_log.jsonl"):
        out.append({"at": str(x.get("finished")), "who": "agent", "actor": "sync", "kind": "sync",
                    "title": _words(f"Data sync ({x.get('mode')}): {'checks passed' if x.get('checks_ok') else 'checks failed'}", 8),
                    "detail": f"{x.get('loaded'):,} rows loaded" if isinstance(x.get("loaded"), int) else "", "money": None,
                    "status": "PASS" if x.get("checks_ok") else "WARN"})
    s = _json(root / "outputs" / "sync" / "last_sync.json")
    if s and s.get("finished") and not any(o["at"] == s["finished"] for o in out):
        out.append({"at": s["finished"], "who": "agent", "actor": "sync", "kind": "sync", "title": _words(f"Data sync ({s.get('mode')})", 8),
                    "detail": "; ".join(s.get("waiting_on_owner") or []), "money": None})
    elif s and s.get("waiting_on_owner"):
        for o in out:
            if o["at"] == s.get("finished"):
                o["detail"] = (o["detail"] + ". " if o["detail"] else "") + "Waiting on you: " + "; ".join(s["waiting_on_owner"])
    return out


def _daily(root: Path) -> list[dict]:
    d = _json(root / "outputs" / "act" / "daily_run.json")
    if not d:
        return []
    t = d.get("tickets") or []
    mail = d.get("approval_email") or {}
    return [{"at": str(d.get("started")), "who": "agent", "actor": "daily run", "kind": "daily_run",
             "title": _words(f"Daily run: {len(t)} actions for you" + (" (dry run)" if d.get("dry_run") else ""), 8),
             "detail": "; ".join(f"{x.get('ticket_id')} {ACTION_WORD.get(x.get('action'), x.get('action'))}" for x in t)
                       + (". Approval email in the outbox, not sent." if mail and not mail.get("sent") else ""),
             "money": None, "control_mode": (d.get("autonomy") or {}).get("control_mode")}]


def log(root, limit=200, kind=None, activity_days=0, **_) -> dict:
    """The one timeline. activity_days > 0 adds that many days of Meta's activity log (the Log screen asks for 30)."""
    from core.console import explore
    root = Path(root)
    try:
        adays = max(0, int(activity_days))
    except (TypeError, ValueError):
        adays = 0
    items = _ledger(root) + _cost_edits(root) + _syncs(root) + _daily(root) + explore.tick_items(root) + (
        explore.activity_items(root, adays) if adays else [])
    items.sort(key=lambda x: (x["at"], x.get("seq", 0)), reverse=True)
    counts = {k: sum(1 for x in items if x["kind"] == k) for k in KINDS}
    kinds = set(str(kind).split(",")) if kind else None
    if kinds:
        items = [x for x in items if x["kind"] in kinds]
    try:
        n = max(1, int(limit))
    except (TypeError, ValueError):
        n = 200
    full = items if not kinds else _ledger(root)
    latest: dict = {}
    for x in full:                     # newest first: a proposal re-made in a later run counts once, at its latest value
        key = x.get("ticket_id") or x["title"]
        if x["kind"] == "proposal" and key not in latest:
            latest[key] = x["money"] or 0
    money = {"approved_per_month": sum(x["money"] or 0 for x in full if x["kind"] == "approval"),
             "rejected_per_month": sum(x["money"] or 0 for x in full if x["kind"] == "rejection"),
             "proposed_per_month": sum(latest.values()), "proposals_unique": len(latest)}
    return {"brand": root.name, "items": items[:n], "total": len(items), "counts": counts, "kinds": list(KINDS), "money": money}
