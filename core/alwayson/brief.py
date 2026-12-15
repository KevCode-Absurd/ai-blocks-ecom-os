"""The morning brief: ONE message a day per brand that a person can read in a minute.

10 Dec (owner): structured, in this order, and no "today so far":

    1. The headline: is yesterday final (settled), and a 2-3 sentence opening from the communications agent.
    2. Yesterday: spend, Meta sales, store sales and orders, profit, ROAS, each next to the 7-day average.
    3. Last 7 days against the 7 days before (totals and change), then day by day (spend, sales, ROAS, purchases).
    4. Campaigns over the last 7 days: spend, share of spend, ROAS, the week before, yesterday.
    5. The top 5-10 actions for today, numbered: media-buyer tickets that take an email reply first (YES 1), then the
       performance analyst's changes (core/alwayson/brief_insights.py: losing ad sets, ads not pulling their weight,
       placements draining money, winners to scale, fading campaigns) and other desks' asks. Each one: what is
       happening, the numbers, what to do, what it should do, how sure, and how to approve. Each is a Board card too.
    6. Also worth knowing: what the always-on watch noticed. 7. Data: each source and the last day it holds.

Every number comes from the warehouse and the numbers engine; the model only writes the words around them.

    python -m core.alwayson brief <brand> --preview     writes outputs/alwayson/brief/preview.html and prints the text
"""

from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path

from core.engine.currency import brand_currency
from core.engine import currency as _cur

ASK_ROUTES = ("ask_owner",)
VIEW_ROUTES = ("view_only",)


def _read(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def inr(x) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "–"
    if not _cur.is_inr():                # another currency: in full, its own symbol and comma grouping ($1,234,567)
        return _cur.money(v, compact=False)
    n = str(int(round(abs(v))))          # Indian grouping: 12,34,567
    if len(n) > 3:
        first, last3 = n[:-3], n[-3:]
        groups = []
        while len(first) > 2:
            groups.insert(0, first[-2:])
            first = first[:-2]
        if first:
            groups.insert(0, first)
        n = ",".join(groups) + "," + last3
    return ("−₹" if v < 0 else "₹") + n


def _ratio(a, b):
    try:
        return float(a) / float(b) if float(b) else None
    except (TypeError, ValueError):
        return None


def _vs(now, avg) -> str:
    """'+12% vs 7-day avg' in plain words, or '' when there is no average."""
    r = _ratio(now, avg)
    if r is None:
        return ""
    d = (r - 1) * 100
    if abs(d) < 3:
        return "about normal"
    return f"{'up' if d > 0 else 'down'} {abs(d):.0f}% on the 7-day average"


def _numbers(root: Path, y: date) -> tuple[dict, dict]:
    """(yesterday, daily average of the 7 days to yesterday, daily average of the 7 days before those): spend, meta sales, purchases, store sales, orders, profit."""
    from core.console import numbers_engine

    def pick(v: dict, days: int) -> dict:
        c = v.get("canonical") or {}
        ov, fo = c.get("overview") or {}, c.get("founder") or {}
        f = lambda x: (float(x) / days) if isinstance(x, (int, float)) else None
        return {"spend": f(ov.get("meta_spend")), "meta_sales": f(ov.get("meta_revenue")),
                "purchases": f(ov.get("meta_purchases")), "store_sales": f(ov.get("store_revenue")),
                "orders": f(ov.get("store_orders")),
                "profit": f(fo.get("net_income") if fo.get("net_income") is not None else fo.get("profit_after_ads")),
                "profit_label": "net income" if fo.get("net_income") is not None else "profit after ads"}
    one = numbers_engine.verify_window(root, y.isoformat(), y.isoformat())
    week = numbers_engine.verify_window(root, (y - timedelta(days=6)).isoformat(), y.isoformat())
    prev = numbers_engine.verify_window(root, (y - timedelta(days=13)).isoformat(), (y - timedelta(days=7)).isoformat())
    return pick(one, 1), pick(week, 7), pick(prev, 7)


def _tickets(root: Path) -> tuple[list[dict], list[dict]]:
    """(waiting for a yes, view-only suggestions) as cards, from the last daily run."""
    from core.act import notify
    run = _read(Path(root) / "outputs" / "act" / "daily_run.json", {}) or {}
    full = _read(Path(root) / "outputs" / "act" / "tickets.json", []) or []
    by_id = {t.get("ticket_id"): t for t in (full if isinstance(full, list) else full.values()) if isinstance(t, dict)}
    cur = brand_currency(root)
    ask, view = [], []
    for e in run.get("tickets") or []:
        t = by_id.get(e.get("ticket_id"))
        if not t:
            continue
        c = notify.card(t, e.get("why", ""), cur)
        c["action"] = t.get("action")
        (ask if e.get("route") in ASK_ROUTES else view if e.get("route") in VIEW_ROUTES else []).append(c)
    return ask, view


def _notes(con) -> tuple[list[dict], list[int], list[int]]:
    """What waited for the brief: the gate's digest rows and outbox notes. (items, digest ids, outbox ids)"""
    items, dig, ob = [], [], []
    if con is None:
        return items, dig, ob
    for r in con.execute("SELECT id, kind, text, money FROM digest WHERE sent_at IS NULL ORDER BY money DESC, id").fetchall():
        items.append({"text": r["text"].strip().splitlines()[0][:300], "money": r["money"] or 0})
        dig.append(r["id"])
    for r in con.execute("SELECT id, text FROM outbox WHERE status='for_brief' ORDER BY id").fetchall():
        first = r["text"].strip().splitlines()
        if first and first[0].startswith("Daily run "):   # its tickets are listed in full above; keep only problems
            keep = [x for x in first[1:] if x.startswith("Needs a look")]
            if keep:
                items.append({"text": keep[0][:300], "money": 0})
        elif first:
            items.append({"text": " ".join(first)[:300], "money": 0})
        ob.append(r["id"])
    return items, dig, ob


def _sources(root: Path, settle: dict) -> list[str]:
    from core.alwayson import autosync
    out = []
    if settle.get("meta_to"):
        out.append(f"Meta: days up to {settle['meta_to']}")
    if settle.get("store_to"):
        out.append(f"Store orders: up to {settle['store_to']}")
    st = autosync.state(root)
    last = max([x for x in ((st.get("quick") or {}).get("finished"), (st.get("nightly") or {}).get("finished")) if x] or [""])
    if last:
        out.append(f"Last automatic pull: {last.replace('T', ' ')[:16]}")
    for m in autosync.manual_sources(root):
        out.append(f"{m['source']}: last came in {m['last']} ({m['how']})")
    return out


PRIO = {"P0": "P0 · Do today", "P1": "P1 · This week", "P2": "P2 · When you can", "P3": "P3 · Worth knowing",
        "P4": "P4 · For your information"}
RUBRIC_LABELS = (("revenue", "Revenue"), ("cost", "Cost"), ("brand", "Brand"), ("confidence", "Confidence"),
                 ("urgency", "Urgency"))


def build(root: Path, con=None, today: date | None = None, batch: dict | None = None, *, items: list | None = None,
          ai: bool = True, caller=None, checker=None) -> dict:
    """{subject, text, html, ...}: _build, every amount in the brand's currency."""
    with _cur.use(brand_currency(root)):
        return _build(root, con, today, batch, items=items, ai=ai, caller=caller, checker=checker)


def _build(root: Path, con=None, today: date | None = None, batch: dict | None = None, *, items: list | None = None,
           ai: bool = True, caller=None, checker=None) -> dict:
    """{subject, text, html, ...}. The communications agent (core/alwayson/comms.py) collects, scores and writes the
    items; this lays them out. `batch` (notify.send_batch, dry run) numbers the changes that need a yes and puts the
    reply tag in the subject, so a reply of YES 1 3 approves those."""
    from core.act import notify
    from core.alwayson import autosync, comms
    root = Path(root)
    today = today or date.today()
    y = today - timedelta(days=1)
    cfg = notify.load_config(root)
    brand = cfg.get("brand_name") or root.name
    st = _read(root / "outputs" / "sync" / "settle.json", {}) or {}
    if st.get("day") != y.isoformat():
        st = autosync.settle(root, y)
    try:
        yd, avg, prev = _numbers(root, y)
    except Exception:
        yd, avg, prev = {}, {}, {}
    all_items = items if items is not None else comms.collect(root, con)
    shown = [i for i in all_items if i.get("kind") != "skip"]
    nums = {v: int(k) for k, v in ((batch or {}).get("tickets") or {}).items()}
    sources = _sources(root, st)
    day_name = f"{y:%a} {y.day} {y:%b}"
    settled = bool(st.get("settled"))
    roas = _ratio(yd.get("meta_sales"), yd.get("spend"))
    perf = {"days": [], "week": {}, "prev_week": {}, "campaigns": []}
    try:
        from core.alwayson import brief_insights
        perf = brief_insights.performance(root, y)
    except Exception:
        pass
    week = {k: (v * 7 if isinstance(v, float) else v) for k, v in (avg or {}).items()}
    before = {k: (v * 7 if isinstance(v, float) else v) for k, v in (prev or {}).items()}
    wroas, proas = (perf["week"] or {}).get("roas"), (perf["prev_week"] or {}).get("roas")
    span = f"{(y - timedelta(days=6)).day} {(y - timedelta(days=6)):%b} to {y.day} {y:%b}"
    ran = [c for c in perf["campaigns"] if c["spend"] > 0]
    camps, stopped = ran[:6], len(perf["campaigns"]) - len(ran)
    rnd = lambda d: {k: (round(v) if isinstance(v, float) else v) for k, v in (d or {}).items()}
    context = {"brand": brand, "yesterday": day_name, "yesterday_final": settled,
               "why_not_final": st.get("why_not") or [], "yesterday_numbers": rnd(yd),
               "seven_day_daily_average": rnd(avg),
               "change_vs_7_day_average": {k: _vs(yd.get(k), avg.get(k)) for k in ("spend", "meta_sales", "store_sales",
                                                                                   "orders", "profit") if _vs(yd.get(k), avg.get(k))},
               "return_on_ad_spend_yesterday": round(roas, 2) if roas else None,
               "last_7_days": {**rnd(week), "roas": round(wroas, 2) if wroas else None},
               "the_7_days_before": {**rnd(before), "roas": round(proas, 2) if proas else None},
               "change_on_the_7_days_before": {k: _pct(week.get(k), before.get(k)) for k in ("spend", "meta_sales",
                                               "store_sales", "orders", "profit") if _pct(week.get(k), before.get(k))},
               "campaigns_last_7_days": [{"name": c["name"], "spend": round(c["spend"]), "roas": _r2(c["roas"]),
                                          "share_of_spend_pct": round((c["share"] or 0) * 100),
                                          "roas_week_before": _r2(c["prev_roas"])} for c in camps],
               "decisions_waiting": sum(1 for i in shown if i.get("needs_yes")),
               "do_today": sum(1 for i in shown if i["priority"] == "P0")}
    w = comms.write(root, shown, context, caller=caller, checker=checker) if (ai and shown) else \
        {"opening": "", "texts": {i["id"]: comms.template_text(i) for i in shown}, "model": "", "checked": False,
         "flagged": [], "error": "AI writing off for this brief"}
    if not w.get("opening"):      # the model's opening was flagged or missing: the numbers say it plainly
        w["opening"] = _rules_opening(yd, roas, week, before, wroas, proas)

    # the actions: media-buyer tickets that take a reply first (their numbers are the reply numbers), then the rest by
    # rank; notices from the always-on watch go under "Also worth knowing"
    acts = [i for i in shown if i.get("kind") != "notice"]
    acts = [i for i in acts if nums.get(i["id"])] + [i for i in acts if not nums.get(i["id"])]
    more = max(0, len(acts) - MAX_ACTIONS)
    acts = acts[:MAX_ACTIONS]
    notes = [i for i in shown if i.get("kind") == "notice"]
    num = {it["id"]: n for n, it in enumerate(acts, 1)}
    asks = [i for i in shown if i.get("needs_yes")]
    p0 = sum(1 for i in shown if i["priority"] == "P0")
    bits = [f"sales {inr(yd.get('store_sales'))}", f"spend {inr(yd.get('spend'))}"]
    if yd.get("profit") is not None:
        bits.append(f"{yd['profit_label']} {inr(yd['profit'])}")
    need = (f"{len(acts)} action{'s' if len(acts) != 1 else ''} for today" if acts else
            f"{len(shown)} thing{'s' if len(shown) != 1 else ''} to look at" if shown else "nothing needs you")
    subject = (f"{'[P0] ' if p0 else ''}{brand} · {day_name}: " + ", ".join(bits) + f" · {need}"
               + ("" if settled else " · numbers not final"))
    if batch and batch.get("subject"):
        tag = notify.BATCH_SUBJECT.search(batch["subject"])
        if tag:
            subject += f" {tag.group(0)}"
    if settled:
        head = f"Yesterday ({day_name}) is final: Meta and the store both have the day and every number check passed."
    else:
        head = (f"Yesterday ({day_name}) is not final yet: " + "; ".join(st.get("why_not") or ["not checked yet"])[:300]
                + ". The agent checks again at the next pull.")
    rows = [("Meta spend", yd.get("spend"), avg.get("spend"), True),
            ("Meta sales (Meta's own count)", yd.get("meta_sales"), avg.get("meta_sales"), True),
            ("Store sales", yd.get("store_sales"), avg.get("store_sales"), True),
            ("Store orders", yd.get("orders"), avg.get("orders"), False)]
    if yd.get("profit") is not None:
        rows.append((yd["profit_label"].capitalize(), yd.get("profit"), avg.get("profit"), True))
    wrows = [(name, week.get(k), before.get(k), money) for name, k, money in
             (("Meta spend", "spend", True), ("Meta sales (Meta's own count)", "meta_sales", True),
              ("Store sales", "store_sales", True), ("Store orders", "orders", False))]
    if week.get("profit") is not None:
        wrows.append(((yd.get("profit_label") or "profit").capitalize(), week.get("profit"), before.get("profit"), True))

    def val(v, money):
        return inr(v) if money else ("–" if v is None else f"{v:,.0f}")

    def how(it):
        if nums.get(it["id"]):
            return f"Reply YES {nums[it['id']]} to approve, or approve it on the Board"
        if it.get("needs_yes"):
            return "Approve or reject it in the app: Board"
        if it.get("you_do_it"):
            return "You do this one in Ads Manager"
        return "For your information"

    T = [subject, ""]
    if w.get("opening"):
        T += [w["opening"], ""]
    T += [head, "", f"YESTERDAY ({day_name})"]
    for name, v, a, money in rows:
        T.append(f"  {name}: {val(v, money)}" + (f"  ({_vs(v, a)})" if _vs(v, a) else ""))
    if roas is not None:
        T.append(f"  Return on ad spend (Meta's count): {roas:.2f}")
    T += ["", f"LAST 7 DAYS ({span}) against the 7 days before"]
    for name, v, b, money in wrows:
        T.append(f"  {name}: {val(v, money)}  ({val(b, money)} before" + (f", {_pct(v, b)}" if _pct(v, b) else "") + ")")
    if wroas is not None:
        T.append(f"  Return on ad spend: {wroas:.2f}" + (f"  ({proas:.2f} before)" if proas is not None else ""))
    if perf["days"]:
        T += ["", "DAY BY DAY (Meta)"]
        for d in perf["days"]:
            dd = date.fromisoformat(d["day"])
            T.append(f"  {dd:%a} {dd.day}: spend {inr(d['spend'])}, sales {inr(d['value'])}, ROAS "
                     + (f"{d['roas']:.2f}" if d["roas"] is not None else "–")
                     + f", {d['purchases']:.0f} purchase{'' if d['purchases'] == 1 else 's'}")
    if camps:
        T += ["", "CAMPAIGNS, LAST 7 DAYS"]
        for c in camps:
            T.append(f"  {c['name']}: spend {inr(c['spend'])} ({(c['share'] or 0) * 100:.0f}% of spend), ROAS "
                     + (f"{c['roas']:.2f}" if c["roas"] is not None else "–")
                     + (f" ({c['prev_roas']:.2f} the week before)" if c["prev_roas"] is not None else "")
                     + (f"; yesterday {inr(c['y_spend'])}" + (f" at {c['y_roas']:.2f}" if c["y_roas"] is not None else "")
                        if c["y_spend"] else "; nothing spent yesterday"))
        if stopped:
            T.append(f"  ({stopped} campaign{'s' if stopped != 1 else ''} that ran the week before spent nothing this week.)")
    T += ["", f"TOP {len(acts)} ACTIONS FOR TODAY" if acts else "ACTIONS FOR TODAY"]
    if not acts:
        T.append("  Nothing to change today.")
    for it in acts:
        tx = w["texts"].get(it["id"]) or comms.template_text(it)
        T.append(f"  {num[it['id']]}. [{it['priority']}] {tx.get('headline') or it['title']}")
        T += [f"     {x}" for x in _compact(tx)]
        T.append(f"     {it['agent']} · {how(it)}")
        T.append("")
    if more:
        T += [f"  {more} more on the Board.", ""]
    if notes:
        T.append("ALSO WORTH KNOWING")
        for it in notes:
            tx = w["texts"].get(it["id"]) or comms.template_text(it)
            T.append(f"  • {tx.get('headline') or it['title']}" + (f": {tx['summary']}" if tx.get("summary") else ""))
        T.append("")
    T.append("DATA")
    T += [f"  - {s}" for s in sources]
    T += ["", "One message a day from your AI team. To change what you get and when: the app, Settings > Notifications."]
    text = "\n".join(T)
    return {"subject": subject, "text": text,
            "html": _html(brand, day_name, head, settled, rows, roas, wrows, wroas, proas, span, perf, camps, acts, more,
                          notes, num, how, w, sources, bool(batch and asks), val, stopped),
            "changes": len(shown), "asks": len(asks), "settled": settled, "items": shown, "writer": w,
            "actions": [i.get("act") for i in shown if i.get("act")],
            "digest_ids": [i["digest_id"] for i in all_items if i.get("digest_id")],
            "outbox_ids": [i["outbox_id"] for i in all_items if i.get("outbox_id")], "day": y.isoformat()}


MAX_ACTIONS = 10


def _rules_opening(yd, roas, week, before, wroas, proas) -> str:
    """Two plain sentences from the numbers, when the model's opening could not be used."""
    s = []
    if yd.get("spend") is not None:
        s.append(f"Yesterday Meta spent {inr(yd.get('spend'))} for {inr(yd.get('meta_sales'))} of Meta sales"
                 + (f" (ROAS {roas:.2f})" if roas is not None else "") + f", and the store took {_f0(yd.get('orders'))} "
                 f"orders worth {inr(yd.get('store_sales'))}.")
    if wroas is not None:
        s.append(f"Over the last 7 days ROAS was {wroas:.2f}" + (f" against {proas:.2f} the week before" if proas else "")
                 + (f", with spend {_pct(week.get('spend'), before.get('spend'))}" if _pct(week.get("spend"), before.get("spend")) else "")
                 + ".")
    return " ".join(s)


def _r2(x):
    return round(x, 2) if isinstance(x, (int, float)) else None


def _pct(now, before) -> str:
    """'up 12%' / 'down 30%' on the earlier number, '' when there is nothing to compare."""
    r = _ratio(now, before)
    if r is None:
        return ""
    d = (r - 1) * 100
    return "about the same" if abs(d) < 3 else f"{'up' if d > 0 else 'down'} {abs(d):.0f}%"


def _compact(tx: dict) -> list[str]:
    """One action in a few lines: what is happening, the numbers, what to do, what it should do, how sure."""
    from core.orchestrator import explain
    ex = explain._clean(tx)
    L = []
    if ex["summary"]:
        L.append(ex["summary"])
    if ex["evidence"]:
        L.append("Numbers: " + "; ".join(ex["evidence"][:3]))
    if ex["steps"]:
        L.append("What to do: " + " ".join(ex["steps"][:2]))
    outs = [f"{lab}: {ex['outcomes'][k]}" for k, lab in explain.OUTCOME_LABELS if ex["outcomes"][k]]
    if outs:
        L.append("What it should do: " + "; ".join(outs))
    if explain.conf_line(ex["confidence"]):
        L.append("How sure: " + explain.conf_line(ex["confidence"]))
    return L


def _f0(x) -> str:
    try:
        return f"{float(x):.0f}"
    except (TypeError, ValueError):
        return "0"


# ------------------------------------------------------------------ html (email): black on white, one column
CSS = ("body{margin:0;background:#f6f6f6;font:15px/1.55 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#111}"
       ".w{max-width:680px;margin:0 auto;background:#fff;padding:28px 28px 20px}"
       "h1{font-size:20px;margin:0 0 6px}h2{font-size:12px;letter-spacing:.07em;text-transform:uppercase;color:#666;"
       "margin:26px 0 8px;border-top:1px solid #eee;padding-top:16px}.sub{color:#444;font-size:14px}"
       ".open{font-size:15px;margin:12px 0 4px}"
       ".pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600;margin-right:6px}"
       ".ok{background:#e8f6ee;color:#11733d}.no{background:#fff4e0;color:#8a5300}.p{background:#111;color:#fff}"
       ".p0{background:#c62828;color:#fff}"
       "table{border-collapse:collapse;width:100%}td,th{padding:6px 0;border-bottom:1px solid #f1f1f1;vertical-align:top}"
       "th{font-size:11px;color:#888;font-weight:600;text-align:right;letter-spacing:.04em;text-transform:uppercase}"
       "th.l{text-align:left}td.v{text-align:right;font-weight:600;white-space:nowrap;padding-left:10px}"
       "td.d{text-align:right;color:#666;font-size:13px;white-space:nowrap;padding-left:12px}"
       ".up{color:#11733d}.dn{color:#c62828}"
       ".card{border:1px solid #e3e3e3;border-radius:10px;padding:12px 16px;margin:10px 0}"
       ".card .t{font-weight:700;font-size:15px;margin:2px 0 6px}.k{color:#666;font-size:13px}"
       ".row{margin:4px 0;font-size:14px}.lab{font-weight:600}.n{display:inline-block;min-width:22px}"
       ".reply{background:#111;color:#fff;border-radius:8px;padding:10px 14px;font-size:14px;margin-top:8px}"
       ".bar{display:inline-block;height:8px;border-radius:2px;background:#111;vertical-align:middle}"
       ".how{margin-top:8px;font-size:13px;color:#111;font-weight:600}"
       "ul{margin:4px 0;padding-left:18px}li{margin:3px 0}.foot{color:#888;font-size:12px;margin-top:22px}")


def _chg(now, before, money=True) -> str:
    """The change as a coloured word for the email ('up 12%' green when more is better)."""
    t = _pct(now, before)
    if not t or t == "about the same":
        return html.escape(t)
    return f"<span class='{'up' if t.startswith('up') else 'dn'}'>{html.escape(t)}</span>"


def _html(brand, day_name, head, settled, rows, roas, wrows, wroas, proas, span, perf, camps, acts, more, notes, num,
          how, w, sources, has_batch, val, stopped=0) -> str:
    from core.alwayson import comms
    e = html.escape
    H = [f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body><div class='w'>",
         f"<h1>{e(brand)} · {e(day_name)}</h1>"]
    if w.get("opening"):
        H.append(f"<div class='open'>{e(w['opening'])}</div>")
    H += [f"<div class='sub'><span class='pill {'ok' if settled else 'no'}'>{'Final' if settled else 'Not final yet'}</span>"
          f"{e(head)}</div>", "<h2>Yesterday</h2><table><tr><th class='l'></th><th>Yesterday</th><th>vs 7-day average</th></tr>"]
    for name, v, a, money in rows:
        H.append(f"<tr><td>{e(name)}</td><td class='v'>{e(val(v, money))}</td><td class='d'>{e(_vs(v, a))}</td></tr>")
    if roas is not None:
        H.append(f"<tr><td>Return on ad spend <span class='k'>(Meta's count)</span></td><td class='v'>{roas:.2f}</td>"
                 "<td class='d'></td></tr>")
    H.append("</table>")
    H.append(f"<h2>Last 7 days · {e(span)}</h2><table><tr><th class='l'></th><th>Last 7 days</th><th>7 days before</th>"
             "<th>Change</th></tr>")
    for name, v, b, money in wrows:
        H.append(f"<tr><td>{e(name)}</td><td class='v'>{e(val(v, money))}</td><td class='d'>{e(val(b, money))}</td>"
                 f"<td class='d'>{_chg(v, b)}</td></tr>")
    if wroas is not None:
        H.append(f"<tr><td>Return on ad spend</td><td class='v'>{wroas:.2f}</td><td class='d'>"
                 f"{'' if proas is None else f'{proas:.2f}'}</td><td class='d'>{_chg(wroas, proas)}</td></tr>")
    H.append("</table>")
    if perf.get("days"):
        top = max([d["spend"] for d in perf["days"]] + [1.0])
        H.append("<h2>Day by day (Meta)</h2><table><tr><th class='l'>Day</th><th class='l'>Spend</th><th></th><th>Sales</th>"
                 "<th>ROAS</th><th>Purchases</th></tr>")
        for d in perf["days"]:
            dd = date.fromisoformat(d["day"])
            H.append(f"<tr><td>{dd:%a} {dd.day}</td><td><span class='bar' style='width:{int(90 * d['spend'] / top)}px'></span>"
                     f"</td><td class='v'>{e(inr(d['spend']))}</td><td class='v'>{e(inr(d['value']))}</td><td class='v'>"
                     + (f"{d['roas']:.2f}" if d["roas"] is not None else "–") + f"</td><td class='v'>{d['purchases']:.0f}</td></tr>")
        H.append("</table>")
    if camps:
        H.append("<h2>Campaigns · last 7 days</h2><table><tr><th class='l'>Campaign</th><th>Spend</th><th>Share</th>"
                 "<th>ROAS</th><th>Week before</th><th>Yesterday</th></tr>")
        for c in camps:
            yv = (e(inr(c["y_spend"])) + (f" at {c['y_roas']:.2f}" if c["y_roas"] is not None else "")) if c["y_spend"] else "paused"
            H.append(f"<tr><td>{e(c['name'])}</td><td class='v'>{e(inr(c['spend']))}</td>"
                     f"<td class='d'>{(c['share'] or 0) * 100:.0f}%</td><td class='v'>"
                     + (f"{c['roas']:.2f}" if c["roas"] is not None else "–") + "</td><td class='d'>"
                     + (f"{c['prev_roas']:.2f}" if c["prev_roas"] is not None else "–") + f"</td><td class='d'>{yv}</td></tr>")
        H.append("</table>")
        if stopped:
            H.append(f"<div class='k'>{stopped} campaign{'s' if stopped != 1 else ''} that ran the week before spent nothing this week.</div>")
    H.append(f"<h2>Top {len(acts)} actions for today</h2>" if acts else "<h2>Actions for today</h2><div>Nothing to change today.</div>")
    if has_batch:
        H.append("<div class='reply'>Reply to this email in your own words for the numbered Meta changes, for example: "
                 "<b>YES 1</b> · <b>NO 2 because it is our best seller this week</b>. Everything else: the Board in the app.</div>")
    for it in acts:
        tx = w["texts"].get(it["id"]) or comms.template_text(it)
        pr = it["priority"]
        H.append(f"<div class='card'><div><span class='pill {'p0' if pr == 'P0' else 'p'}'>{pr}</span>"
                 f"<span class='k'>{e(it['agent'])} · score {it['score']}/10</span></div>"
                 f"<div class='t'><span class='n'>{num[it['id']]}.</span>{e(tx.get('headline') or it['title'])}</div>")
        for line in _compact(tx):
            lab, _, rest = line.partition(": ")
            H.append(f"<div class='row'><span class='lab'>{e(lab)}:</span> {e(rest)}</div>" if rest and lab in
                     ("Numbers", "What to do", "What it should do", "How sure") else f"<div class='row'>{e(line)}</div>")
        H.append(f"<div class='how'>{e(how(it))}</div></div>")
    if more:
        H.append(f"<div class='k'>{more} more on the Board.</div>")
    if notes:
        H.append("<h2>Also worth knowing</h2><ul>")
        for it in notes:
            tx = w["texts"].get(it["id"]) or comms.template_text(it)
            H.append(f"<li><b>{e(tx.get('headline') or it['title'])}</b>" + (f" {e(tx['summary'])}" if tx.get("summary") else "") + "</li>")
        H.append("</ul>")
    H.append("<h2>Data</h2><ul>" + "".join(f"<li>{e(s)}</li>" for s in sources) + "</ul>")
    H.append("<div class='foot'>One message a day from your AI team. To change what you get and when: the app, "
             "Settings &gt; Notifications.</div></div></body></html>")
    return "".join(H)


# ------------------------------------------------------------------ send
def queue(con, root: Path, send: bool, today: date | None = None, *, caller=None, checker=None) -> dict:
    """Build today's brief and put it in the outbox (kind 'brief'); the notes and digest rows it covers are marked,
    and each item is logged (outputs/comms/log.jsonl) with its priority and score."""
    from core.act import notify, refresh
    from core.alwayson import comms, notifications, outbox, store
    root = Path(root)
    pol = notifications.load(root)
    cfg = notify.load_config(root)
    channel = pol["brief"].get("channel") or cfg.get("channel") or "email"
    items = comms.collect(root, con)
    batch = None
    asks = [i for i in items if i.get("needs_yes") and i.get("kind") == "change"]
    if asks and channel == "email" and pol["brief"].get("include_changes", True):
        full = _read(root / "outputs" / "act" / "tickets.json", []) or []
        by_id = {t.get("ticket_id"): t for t in (full if isinstance(full, list) else full.values()) if isinstance(t, dict)}
        waiting = [(by_id[i["id"]], "") for i in asks if i["id"] in by_id]
        try:   # registers the numbered batch (reply YES 1 3); dry run: the brief is the one email that goes out
            batch = notify.send_batch(root, waiting, refresh.env(root), dry_run=True)
            rec = _read(root / "outputs" / "act" / "outbox" / f"batch_{batch['batch']}.json", {}) if batch.get("batch") else {}
            batch["subject"] = rec.get("subject", "")
        except Exception:
            batch = None
    b = build(root, con, today, batch, items=items, caller=caller, checker=checker)
    d = root / "outputs" / "alwayson" / "brief"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{b['day']}.html").write_text(b["html"], encoding="utf-8")
    (d / f"{b['day']}.txt").write_text(b["text"], encoding="utf-8")
    row = outbox.queue(con, root, f"brief:{b['day']}", b["text"], kind="brief", subject=b["subject"], html=b["html"],
                       channel=channel, dedupe=False)
    t = store.iso(store.now())
    con.executemany("UPDATE digest SET sent_at=? WHERE id=?", [(t, i) for i in b["digest_ids"]])
    con.executemany("UPDATE outbox SET status='in_brief' WHERE id=?", [(i,) for i in b["outbox_ids"]])
    comms.log_sent(root, b["items"], batch)
    board = {}
    try:      # the analyst's changes go on the Board, where the owner approves them
        from core.alwayson import brief_insights
        board = brief_insights.post_to_board(root, [x for x in b.get("actions") or [] if x])
    except Exception as ex:
        board = {"error": str(ex)[:200]}
    return {"queued": bool(row), "subject": b["subject"], "items": b["changes"], "asks": b["asks"], "settled": b["settled"],
            "written_by": b["writer"].get("model") or "template", "checked": b["writer"].get("checked"),
            "flagged": b["writer"].get("flagged"), "board": board, "file": str(d / f"{b['day']}.html")}
