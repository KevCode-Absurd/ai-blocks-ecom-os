"""Timers: follow-ups (fire once) and schedules (repeat). A timer never starts a run; the scheduler turns each due
timer into one inbox event and code moves a schedule to its next time, so a failed run does not end the series.

repeat   daily | weekdays | weekly:MON (any day, comma list allowed: weekly:MON,THU) | every:5m | every:2h
at_time  local HH:MM in the timer's time zone (daily, weekdays, weekly); 09:00 stays 09:00 across clock changes.
Missed occurrences (the machine was off): the latest one fires if it is under 12 hours old, older ones are skipped,
then the next fires on time. A once timer's event id is 'timer:<id>'; a schedule's is 'timer:<id>:<occurrence>',
so a crash between writing the event and moving the timer writes no second event.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from core.alwayson import store

DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
CATCH_UP = timedelta(hours=12)


def _zone(tz: str | None):
    if tz:
        try:
            return ZoneInfo(tz)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo


def _every(rule: str) -> timedelta:
    n, unit = int(rule[6:-1]), rule[-1]
    return {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}[unit]


def valid_repeat(rule: str | None) -> bool:
    if rule in (None, "daily", "weekdays"):
        return True
    if rule.startswith("weekly:"):
        return all(d in DAYS for d in rule[7:].split(","))
    if rule.startswith("every:"):
        try:
            return _every(rule) >= timedelta(minutes=1)
        except (ValueError, KeyError):
            return False
    return False


def next_after(after: datetime, rule: str, at_time: str | None, tz: str | None) -> datetime:
    """The first occurrence strictly after `after` (aware datetimes in, UTC out)."""
    if rule.startswith("every:"):
        return after + _every(rule)
    z = _zone(tz)
    hh, mm = (int(x) for x in (at_time or "07:00").split(":"))
    local = after.astimezone(z)
    day = local.date()
    for _ in range(15):
        cand = datetime(day.year, day.month, day.day, hh, mm, tzinfo=z)
        ok = (rule == "daily" or (rule == "weekdays" and cand.weekday() < 5)
              or (rule.startswith("weekly:") and DAYS[cand.weekday()] in rule[7:].split(",")))
        if ok and cand > after:
            return cand.astimezone(store.now().tzinfo)
        day += timedelta(days=1)
    raise ValueError(f"no occurrence for {rule}")


def add(con, kind: str, *, name: str | None = None, note: str = "", session: str = "owner", when: datetime | None = None,
        repeat: str | None = None, at_time: str | None = None, tz: str | None = None) -> int:
    """A follow-up (`when`, no repeat) or a schedule (repeat; first time = next occurrence unless `when` is given).
    A named timer is replaced in place, so `init` can be run again safely."""
    if not valid_repeat(repeat):
        raise ValueError(f"repeat {repeat!r} is not daily, weekdays, weekly:DAY or every:<n>m|h|d")
    t = store.now()
    if repeat is None:
        if when is None or when <= t or when > t + timedelta(days=366):
            raise ValueError("a follow-up needs a time in the next year")
        due = when
    else:
        due = when or next_after(t, repeat, at_time, tz)
    row = (kind, note, session, store.iso(due), repeat, at_time, tz, store.iso(t))
    if name:
        old = con.execute("SELECT id FROM timers WHERE name=?", (name,)).fetchone()
        if old:
            con.execute("UPDATE timers SET kind=?, note=?, session=?, due_at=?, repeat=?, at_time=?, tz=?, created_at=?, "
                        "status='pending' WHERE id=?", (*row, old["id"]))
            return old["id"]
    return con.execute("INSERT INTO timers(kind, note, session, due_at, repeat, at_time, tz, created_at, name) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", (*row, name)).lastrowid


def fire_due(con, at: datetime | None = None) -> list[int]:
    """Write one inbox event per due timer and move each timer on. Returns the new event ids."""
    t = at or store.now()
    out = []
    for r in con.execute("SELECT * FROM timers WHERE status='pending' AND due_at <= ? ORDER BY due_at",
                         (store.iso(t),)).fetchall():
        due = store.parse(r["due_at"])
        payload = {"timer": r["id"], "name": r["name"], "note": r["note"], "due_at": r["due_at"]}
        if not r["repeat"]:
            eid = store.add_event(con, "timer", f"timer:{r['id']}", r["kind"], payload, r["session"])
            con.execute("UPDATE timers SET status='fired', last_fired=? WHERE id=?", (store.iso(t), r["id"]))
        else:
            latest = due                                    # the newest occurrence that is not in the future
            while (n := next_after(latest, r["repeat"], r["at_time"], r["tz"])) <= t:
                latest = n
            eid = None
            if t - latest <= CATCH_UP:
                eid = store.add_event(con, "timer", f"timer:{r['id']}:{store.iso(latest)}", r["kind"],
                                      {**payload, "due_at": store.iso(latest)}, r["session"])
            con.execute("UPDATE timers SET due_at=?, last_fired=? WHERE id=?",
                        (store.iso(next_after(latest, r["repeat"], r["at_time"], r["tz"])), store.iso(t), r["id"]))
        if eid:
            out.append(eid)
    return out


def earliest(con) -> datetime | None:
    r = con.execute("SELECT MIN(due_at) d FROM timers WHERE status='pending'").fetchone()
    return store.parse(r["d"]) if r and r["d"] else None
