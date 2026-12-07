"""Settings > Notifications: what reaches the owner, and when (core/alwayson/notifications.py).

    GET  /api/desk/notifications              the settings in force, the alert list, the last messages and decisions
    POST /api/desk/notifications/save         (owner) the edited settings; moves the morning-brief timer to the new time
    POST /api/desk/notifications/preview      (owner) {ai?} the morning brief as it would go out now, written, never sent

Never sends anything. The only writes are clients/<brand>/notifications.yaml, the brief timer's time in alwayson.db,
and outputs/alwayson/brief/preview.html.
"""

from __future__ import annotations

import json
from pathlib import Path

from core.console.desk_routes import get, post

LAST = 12


def _tail_jsonl(p: Path, n: int) -> list[dict]:
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-n * 4:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out[-n:]


def _messages(root: Path) -> list[dict]:
    from core.alwayson import store
    con = store.connect(root)
    rows = con.execute("SELECT kind, subject, substr(text, 1, 160) AS text, status, created_at, sent_at, channel "
                       "FROM outbox ORDER BY id DESC LIMIT ?", (LAST,)).fetchall()
    return [dict(r) for r in rows]


@get("desk/notifications")
def notifications_view(root, q, ctx):
    from core.alwayson import notifications
    root = Path(root)
    s = notifications.load(root)
    log = _tail_jsonl(root / "outputs" / "comms" / "log.jsonl", 40)
    briefs = sorted((root / "outputs" / "alwayson" / "brief").glob("20*.html"))
    return {
        "settings": s,
        "saved": (root / notifications.FILE).is_file(),
        "alerts": [{"key": k, "label": label, "on": bool(s["alerts"].get(k))}
                   for k, (_, label) in notifications.ALERTS.items()],
        "messages": _messages(root),
        "decisions": [x for x in log if x.get("event") in ("approved", "rejected")][-LAST:][::-1],
        "last_brief": briefs[-1].stem if briefs else None,
    }


notifications_view.nocache = True


def _move_brief_timer(root: Path, at: str) -> bool:
    from core.alwayson import store, timers
    con = store.connect(root)
    t = con.execute("SELECT kind, note, repeat, tz FROM timers WHERE name='morning_brief'").fetchone()
    if not t:
        return False
    timers.add(con, t["kind"], name="morning_brief", note=t["note"] or "", repeat=t["repeat"], at_time=at, tz=t["tz"])
    return True


@post("desk/notifications/save", role="owner", write=True)
def notifications_save(root, body, ctx):
    from core.alwayson import notifications
    root = Path(root)
    before = notifications.load(root)
    c = notifications.save(root, body or {})
    moved = _move_brief_timer(root, c["brief"]["at"]) if c["brief"]["at"] != before["brief"]["at"] else False
    return {"settings": c, "brief_timer_moved": moved}


@post("desk/notifications/preview", role="owner", write=True)
def notifications_preview(root, body, ctx):
    """The brief as it would go out now. Plain wording by default (seconds); ai=true has the communications agent
    write it (about a minute). Numbers the changes like the real brief, without registering a batch or sending."""
    from core.alwayson import brief, comms, store
    root = Path(root)
    con = store.connect(root)
    items = comms.collect(root, con)
    asks = [i["id"] for i in items if i.get("needs_yes") and i.get("kind") == "change"]
    b = brief.build(root, con, items=items, ai=bool((body or {}).get("ai")),
                    batch={"tickets": {str(n): t for n, t in enumerate(asks, 1)}})
    d = root / "outputs" / "alwayson" / "brief"
    d.mkdir(parents=True, exist_ok=True)
    (d / "preview.html").write_text(b["html"], encoding="utf-8")
    return {"subject": b["subject"], "html": b["html"], "items": len(items), "asks": len(asks)}
