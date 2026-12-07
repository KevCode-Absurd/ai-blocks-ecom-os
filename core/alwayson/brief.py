"""The morning brief: ONE message a day per brand that a person can read in a minute.

    1. The headline: is yesterday final (settled), and the one number that moved most.
    2. Yesterday: spend, Meta sales, store sales and orders, profit, each next to the 7-day average.
    3. Today so far (the live snapshot), with the time it was read.
    4. Changes waiting on the owner, numbered. Each says what would change, why in one sentence with the number
       behind it, the money at stake, what happens on a yes, and how to undo it. Email replies: YES 1 3 / NO 2.
       View-only brands get the same list as "make these in Ads Manager".
    5. What the agent noticed (the gate's digest and any note that waited for the brief), most money first.
    6. Data: each source and the last day it holds; anything not pulled on its own.

Built from files and the warehouse only (no AI), so it costs nothing and says the same thing twice in a row.

    python -m core.alwayson brief <brand> --preview     writes outputs/alwayson/brief/preview.html and prints the text
"""

from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path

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
    """(yesterday, 7-day daily average before it): spend, meta sales, purchases, store sales, orders, profit."""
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
    week = numbers_engine.verify_window(root, (y - timedelta(days=7)).isoformat(), (y - timedelta(days=1)).isoformat())
    return pick(one, 1), pick(week, 7)


def _tickets(root: Path) -> tuple[list[dict], list[dict]]:
    """(waiting for a yes, view-only suggestions) as cards, from the last daily run."""
    from core.act import notify
    run = _read(Path(root) / "outputs" / "act" / "daily_run.json", {}) or {}
    full = _read(Path(root) / "outputs" / "act" / "tickets.json", []) or []
    by_id = {t.get("ticket_id"): t for t in (full if isinstance(full, list) else full.values()) if isinstance(t, dict)}
    ask, view = [], []
    for e in run.get("tickets") or []:
        t = by_id.get(e.get("ticket_id"))
        if not t:
            continue
        c = notify.card(t, e.get("why", ""))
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
        yd, avg = _numbers(root, y)
    except Exception:
        yd, avg = {}, {}
    from core.console import live_today
    snap = live_today.snapshot(root) or {}
    live = snap.get("snapshot") if isinstance(snap.get("snapshot"), dict) else snap
    live_ok = isinstance(live, dict) and live.get("date") == today.isoformat()
    all_items = items if items is not None else comms.collect(root, con)
    shown = [i for i in all_items if i.get("kind") != "skip"]
    nums = {v: int(k) for k, v in ((batch or {}).get("tickets") or {}).items()}
    sources = _sources(root, st)
    day_name = f"{y:%a} {y.day} {y:%b}"
    settled = bool(st.get("settled"))
    roas = _ratio(yd.get("meta_sales"), yd.get("spend"))
    rnd = lambda d: {k: (round(v) if isinstance(v, float) else v) for k, v in (d or {}).items()}
    context = {"brand": brand, "yesterday": day_name, "yesterday_final": settled,
               "why_not_final": st.get("why_not") or [], "yesterday_numbers": rnd(yd),
               "seven_day_daily_average": rnd(avg),
               "change_vs_7_day_average": {k: _vs(yd.get(k), avg.get(k)) for k in ("spend", "meta_sales", "store_sales",
                                                                                   "orders", "profit") if _vs(yd.get(k), avg.get(k))},
               "return_on_ad_spend_yesterday": round(roas, 2) if roas else None,
               "today_so_far": rnd(live.get("meta")) if live_ok else None,
               "decisions_waiting": sum(1 for i in shown if i.get("needs_yes")),
               "do_today": sum(1 for i in shown if i["priority"] == "P0")}
    w = comms.write(root, shown, context, caller=caller, checker=checker) if (ai and shown) else \
        {"opening": "", "texts": {i["id"]: comms.template_text(i) for i in shown}, "model": "", "checked": False,
         "flagged": [], "error": "AI writing off for this brief"}

    asks = [i for i in shown if i.get("needs_yes")]
    p0 = sum(1 for i in shown if i["priority"] == "P0")
    bits = [f"sales {inr(yd.get('store_sales'))}", f"spend {inr(yd.get('spend'))}"]
    if yd.get("profit") is not None:
        bits.append(f"{yd['profit_label']} {inr(yd['profit'])}")
    need = (f"{len(asks)} decision{'s' if len(asks) != 1 else ''} for you" if asks else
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

    def val(v, money):
        return inr(v) if money else ("–" if v is None else f"{v:,.0f}")

    def label(it):
        n = nums.get(it["id"])
        return f"{n}." if n else "•"

    T = [subject, ""]
    if w.get("opening"):
        T += [w["opening"], ""]
    T += [head, "", f"YESTERDAY ({day_name})"]
    for name, v, a, money in rows:
        T.append(f"  {name}: {val(v, money)}" + (f"  ({_vs(v, a)})" if _vs(v, a) else ""))
    if roas is not None:
        T.append(f"  Return on ad spend (sales per rupee, Meta's count): {roas:.2f}")
    T.append("")
    if live_ok:
        m = live.get("meta") or {}
        T += [f"TODAY SO FAR (read {str(live.get('as_of', ''))[11:16]})",
              f"  Spend {inr(m.get('spend'))}, Meta sales {inr(m.get('revenue'))}, {_f0(m.get('purchases'))} purchases", ""]
    if asks:
        T += ["HOW TO REPLY", "  Reply to this email in your own words, for example: YES 1 3 · NO 2 because it is our best "
              "seller this week · YES to all." if batch else "  Approve or reject them in the app: Actions.", ""]
    for pr in ("P0", "P1", "P2", "P3", "P4"):
        group = [i for i in shown if i["priority"] == pr]
        if not group:
            continue
        T.append(PRIO[pr].upper())
        for it in group:
            tx = w["texts"].get(it["id"]) or comms.template_text(it)
            r = it["rubric"]
            T.append(f"  {label(it)} {tx.get('headline') or it['title']}")
            T.append(f"     {it['agent']} · score {it['score']}/10 (" + ", ".join(f"{lab} {r[k]:.0f}" for k, lab in RUBRIC_LABELS)
                     + ")" + (" · needs your yes" if it.get("needs_yes") else " · you do it in Ads Manager" if it.get("you_do_it") else ""))
            for f, lab in (("now", "Now"), ("suggest", "We suggest"), ("affects", "What it touches"), ("expect", "What we expect"),
                           ("at_stake", "Money at stake"), ("upside", "Upside"), ("risks", "Risks"),
                           ("if_nothing", "If you do nothing"), ("undo", "Undo")):
                if tx.get(f):
                    T.append(f"     {lab}: {tx[f]}")
            T.append("")
    T.append("DATA")
    T += [f"  - {s}" for s in sources]
    T += ["", "One email a day from your AI team. To change what you get and when: the app, Settings > Notifications."]
    text = "\n".join(T)
    return {"subject": subject, "text": text,
            "html": _html(brand, day_name, head, settled, rows, roas, live if live_ok else None, shown, w, nums,
                          sources, bool(batch and asks), val),
            "changes": len(shown), "asks": len(asks), "settled": settled, "items": shown, "writer": w,
            "digest_ids": [i["digest_id"] for i in all_items if i.get("digest_id")],
            "outbox_ids": [i["outbox_id"] for i in all_items if i.get("outbox_id")], "day": y.isoformat()}


def _f0(x) -> str:
    try:
        return f"{float(x):.0f}"
    except (TypeError, ValueError):
        return "0"


# ------------------------------------------------------------------ html (email): black on white, one column
CSS = ("body{margin:0;background:#f6f6f6;font:15px/1.55 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#111}"
       ".w{max-width:660px;margin:0 auto;background:#fff;padding:28px 28px 20px}"
       "h1{font-size:20px;margin:0 0 6px}h2{font-size:12px;letter-spacing:.07em;text-transform:uppercase;color:#666;"
       "margin:26px 0 8px;border-top:1px solid #eee;padding-top:16px}.sub{color:#444;font-size:14px}"
       ".open{font-size:15px;margin:12px 0 4px}"
       ".pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600;margin-right:6px}"
       ".ok{background:#e8f6ee;color:#11733d}.no{background:#fff4e0;color:#8a5300}.p{background:#111;color:#fff}"
       ".p0{background:#c62828;color:#fff}"
       "table{border-collapse:collapse;width:100%}td{padding:6px 0;border-bottom:1px solid #f1f1f1;vertical-align:top}"
       "td.v{text-align:right;font-weight:600;white-space:nowrap}td.d{text-align:right;color:#666;font-size:13px;"
       "white-space:nowrap;padding-left:12px}.card{border:1px solid #e3e3e3;border-radius:10px;padding:14px 16px;margin:10px 0}"
       ".card .t{font-weight:700;font-size:16px;margin:2px 0 6px}.meta{color:#666;font-size:12px;margin-bottom:8px}"
       ".row{margin:5px 0}.lab{font-weight:600}.k{color:#666;font-size:13px}.n{display:inline-block;min-width:24px}"
       ".reply{background:#111;color:#fff;border-radius:8px;padding:10px 14px;font-size:14px;margin-top:8px}"
       ".bar{display:inline-block;height:6px;border-radius:3px;background:#111;vertical-align:middle;margin-left:4px}"
       "ul{margin:4px 0;padding-left:18px}li{margin:3px 0}.foot{color:#888;font-size:12px;margin-top:22px}")


def _html(brand, day_name, head, settled, rows, roas, live, shown, w, nums, sources, has_batch, val) -> str:
    from core.alwayson import comms
    e = html.escape
    H = [f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body><div class='w'>",
         f"<h1>{e(brand)} · {e(day_name)}</h1>"]
    if w.get("opening"):
        H.append(f"<div class='open'>{e(w['opening'])}</div>")
    H += [f"<div class='sub'><span class='pill {'ok' if settled else 'no'}'>{'Final' if settled else 'Not final yet'}</span>"
          f"{e(head)}</div>", "<h2>Yesterday</h2><table>"]
    for name, v, a, money in rows:
        H.append(f"<tr><td>{e(name)}</td><td class='v'>{e(val(v, money))}</td><td class='d'>{e(_vs(v, a))}</td></tr>")
    if roas is not None:
        H.append(f"<tr><td>Return on ad spend <span class='k'>(sales per rupee, Meta's count)</span></td>"
                 f"<td class='v'>{roas:.2f}</td><td class='d'></td></tr>")
    H.append("</table>")
    if live:
        m = live.get("meta") or {}
        H.append(f"<h2>Today so far <span class='k'>(read {e(str(live.get('as_of', ''))[11:16])})</span></h2>"
                 f"<div>Spend <b>{e(inr(m.get('spend')))}</b> · Meta sales <b>{e(inr(m.get('revenue')))}</b> · "
                 f"{_f0(m.get('purchases'))} purchases</div>")
    if any(i.get("needs_yes") for i in shown):
        H.append("<div class='reply'>" + ("Reply to this email in your own words, for example: <b>YES 1 3</b> · "
                                         "<b>NO 2 because it is our best seller this week</b> · <b>YES to all</b>."
                                         if has_batch else "Approve or reject the numbered changes in the app: Actions.")
                 + "</div>")
    for pr in ("P0", "P1", "P2", "P3", "P4"):
        group = [i for i in shown if i["priority"] == pr]
        if not group:
            continue
        H.append(f"<h2>{e(PRIO[pr])}</h2>")
        for it in group:
            tx = w["texts"].get(it["id"]) or comms.template_text(it)
            r = it["rubric"]
            n = nums.get(it["id"])
            tag = ("needs your yes" if it.get("needs_yes") else "you do it in Ads Manager" if it.get("you_do_it") else
                   "for your information")
            scores = " · ".join(f"{lab} {r[k]:.0f}" for k, lab in RUBRIC_LABELS)
            H.append(f"<div class='card'><div><span class='pill {'p0' if pr == 'P0' else 'p'}'>{pr}</span>"
                     f"<span class='k'>{e(it['agent'])} · {e(tag)}</span></div>"
                     f"<div class='t'><span class='n'>{f'{n}.' if n else ''}</span>{e(tx.get('headline') or it['title'])}</div>"
                     f"<div class='meta'>Score {it['score']}/10 <span class='bar' style='width:{int(it['score'] * 8)}px'></span>"
                     f" &nbsp; {e(scores)}</div>")
            for f, lab in (("now", "Now"), ("suggest", "We suggest"), ("affects", "What it touches"),
                           ("expect", "What we expect"), ("at_stake", "Money at stake"), ("upside", "Upside"),
                           ("risks", "Risks"), ("if_nothing", "If you do nothing"), ("undo", "Undo")):
                if tx.get(f):
                    H.append(f"<div class='row'><span class='lab'>{lab}:</span> " + e(str(tx[f])).replace("\n", "<br>")
                             + "</div>")
            H.append("</div>")
    if not shown:
        H.append("<h2>Decisions</h2><div>Nothing needs you today.</div>")
    H.append("<h2>Data</h2><ul>" + "".join(f"<li>{e(s)}</li>" for s in sources) + "</ul>")
    H.append("<div class='foot'>One email a day from your AI team. Scores: revenue, cost, brand, confidence and urgency, "
             "each out of 10. To change what you get and when: the app, Settings &gt; Notifications.</div></div></body></html>")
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
    return {"queued": bool(row), "subject": b["subject"], "items": b["changes"], "asks": b["asks"], "settled": b["settled"],
            "written_by": b["writer"].get("model") or "template", "checked": b["writer"].get("checked"),
            "flagged": b["writer"].get("flagged"), "file": str(d / f"{b['day']}.html")}
