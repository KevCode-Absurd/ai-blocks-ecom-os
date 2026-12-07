"""The interrupt gate: should something the agent noticed ON ITS OWN reach the owner now, or wait for the evening digest?

    ping now  if  P x money_at_stake  >  (1 - P) x interrupt_cost        (expected value of interrupting beats its cost)
              and it is not quiet hours, and fewer than max_interrupts_per_day pings went out today
    always now  when `urgent` (money is going out wrong right now, or a step broke): urgent skips the quiet hours and the
              daily cap, up to twice the cap, so a storm of alarms still cannot flood the owner
    otherwise  the digest: one evening message (timer `job:digest`) lists everything that waited
P is how often the owner found this kind of finding useful: (useful + 1) / (rated + 2), from the feedback table
(`python -m core.alwayson feedback <brand> <kind> useful|not`), so it starts at 0.5 and learns from the owner.

Only proactive findings pass through here. A change waiting for the owner's yes, and answers to the owner's own
questions, go straight to the outbox as before. Why: CS329Z lecture 19 (mixed initiative: interrupt only when the
value beats the cost; false alarms were 50-65% in the studies shown) and the book's chapter 3 (proactive, not
intrusive; one digest for what is not urgent).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from pathlib import Path

from core.alwayson import outbox, store


def knobs(root: Path) -> dict:
    from core.alwayson import notifications
    from core.engine.tuning import Tuning
    t = Tuning(root)
    k = {"max": int(t.get("alwayson.max_interrupts_per_day", 3)), "quiet": str(t.get("alwayson.quiet_hours", "") or ""),
         "cost": float(t.get("alwayson.interrupt_cost_inr", 500)), "tz": t.get("alwayson.timezone", "") or None,
         "brief": False, "wake_me": True}
    pol = notifications.load(root)
    if pol["brief"]["on"]:   # the owner's Settings > Notifications decide (notifications.yaml)
        k.update(max=int(pol["max_alerts_per_day"]), quiet=pol["quiet_hours"], brief=True, wake_me=bool(pol["wake_me"]),
                 alerts=pol["alerts"])
    return k


def _local(at: datetime, tz: str | None) -> datetime:
    from core.alwayson.timers import _zone
    return at.astimezone(_zone(tz))


def in_quiet_hours(spec: str, local: datetime) -> bool:
    """'22:00-08:00' wraps past midnight; '13:00-14:00' does not. A blank or malformed spec means no quiet hours."""
    try:
        a, b = (time.fromisoformat(x.strip()) for x in spec.split("-"))
    except (ValueError, AttributeError):
        return False
    t = local.time().replace(second=0, microsecond=0)
    return (a <= t < b) if a < b else (t >= a or t < b)


def usefulness(con, kind: str) -> float:
    r = con.execute("SELECT COALESCE(SUM(useful), 0), COUNT(*) FROM feedback WHERE kind=?", (kind,)).fetchone()
    return (r[0] + 1) / (r[1] + 2)


def record_feedback(con, kind: str, useful: bool, note: str = "") -> float:
    con.execute("INSERT INTO feedback(kind, useful, note, created_at) VALUES (?,?,?,?)",
                (kind, int(bool(useful)), note[:300], store.iso(store.now())))
    return usefulness(con, kind)


def pings_today(con, local_day: str) -> int:
    return int(store.get(con, f"pings:{local_day}", "0"))


def decide(con, root: Path, *, kind: str, money: float, urgent: bool = False, at: datetime | None = None,
           k: dict | None = None) -> tuple[str, str]:
    """('now' | 'digest', the reason in plain words)."""
    k = k or knobs(root)
    local = _local(at or store.now(), k["tz"])
    sent = pings_today(con, local.date().isoformat())
    if k.get("brief"):
        from core.alwayson import notifications
        ak = notifications.alert_key(kind)
        if not ak or not (k.get("alerts") or {}).get(ak):
            return "digest", "this kind of alert is off in Settings > Notifications: it goes in the morning brief"
        if in_quiet_hours(k["quiet"], local) and not k.get("wake_me"):
            return "digest", f"quiet hours ({k['quiet']}): it goes in the morning brief"
        if sent >= k["max"]:
            return "digest", f"already {sent} alert(s) today (limit {k['max']}): it goes in the morning brief"
        if urgent:
            return "now", "urgent, and this alert is switched on"
    if urgent and sent < 2 * max(k["max"], 1):
        return "now", "urgent: money is going out wrong now, or something broke"
    if in_quiet_hours(k["quiet"], local):
        return "digest", f"quiet hours ({k['quiet']})"
    if sent >= k["max"]:
        return "digest", f"already {sent} ping(s) today (limit {k['max']})"
    p = usefulness(con, kind)
    gain, cost = p * float(money or 0), (1 - p) * k["cost"]
    if gain > cost:
        return "now", f"worth a ping: {p:.0%} likely useful x Rs {money:,.0f} at stake beats Rs {cost:,.0f} of interruption"
    return "digest", f"not worth a ping yet: {p:.0%} likely useful x Rs {money:,.0f} at stake"


def offer(con, root: Path, key: str, text: str, *, kind: str, money: float = 0.0, urgent: bool = False,
          at: datetime | None = None, k: dict | None = None) -> dict:
    """Send a proactive finding now (through the outbox) or keep it for the digest. Returns what happened and why."""
    text = (text or "").strip()
    if not text or text.upper() == "SILENT":
        return {"route": "silent", "why": "nothing to say"}
    k = k or knobs(root)
    route, why = decide(con, root, kind=kind, money=money, urgent=urgent, at=at, k=k)
    if route == "now":
        if outbox.queue(con, root, key, text, kind="alert"):
            day = _local(at or store.now(), k["tz"]).date().isoformat()
            store.put(con, f"pings:{day}", str(pings_today(con, day) + 1))
        return {"route": "now", "why": why}
    con.execute("INSERT OR IGNORE INTO digest(key, kind, text, money, created_at) VALUES (?,?,?,?,?)",
                (key, kind, text, float(money or 0), store.iso(at or store.now())))
    return {"route": "digest", "why": why}


def digest_text(con, at: datetime | None = None, heading: str = "") -> tuple[str, list[int]]:
    rows = con.execute("SELECT id, kind, text, money FROM digest WHERE sent_at IS NULL ORDER BY money DESC, id").fetchall()
    if not rows:
        return "SILENT", []
    L = [heading or f"Today's digest: {len(rows)} thing(s) the agent noticed that did not need a ping"]
    for r in rows[:12]:
        first = r["text"].strip().splitlines()[0][:300]
        L.append(f"- {first}")
    if len(rows) > 12:
        L.append(f"- and {len(rows) - 12} more on the console's Agent screen.")
    L.append("Tell the agent which were useful: python -m core.alwayson feedback <brand> <kind> useful|not")
    return "\n".join(L), [r["id"] for r in rows]


def send_digest(con, root: Path, at: datetime | None = None, heading: str = "") -> dict:
    from core.alwayson import notifications
    pol = notifications.load(root)
    if pol["brief"]["on"] and not pol["evening_digest"]:
        return {"items": 0, "kept_for_brief": True}     # the morning brief lists these (core/alwayson/brief.py)
    text, ids = digest_text(con, at, heading)
    if not ids:
        return {"items": 0}
    t = at or store.now()
    outbox.queue(con, root, f"digest:{store.iso(t)}", text)
    con.executemany("UPDATE digest SET sent_at=? WHERE id=?", [(store.iso(t), i) for i in ids])
    return {"items": len(ids)}


def prune(con, keep_days: int = 30) -> None:
    cut = store.iso(store.now() - timedelta(days=keep_days))
    con.execute("DELETE FROM digest WHERE sent_at IS NOT NULL AND sent_at < ?", (cut,))
