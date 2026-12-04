"""The always-on store: one SQLite file per brand (clients/<brand>/alwayson.db), WAL mode.

Tables, after Anthropic's "Building always-on agents" and waku-agent's state.db:
    events   the inbox. Every source writes here and nothing calls the agent directly.
             UNIQUE(source, external_id) drops a redelivery. pending -> claimed -> done | failed (or back to pending
             with not_before, when a run is deferred).
    timers   follow-ups (once) and schedules (repeat). Code, never the model, moves a schedule to its next time.
    runs     one row per worker run; the outbox key of a run's reply is '<run id>:0', so a replayed run writes no
             second reply.
    outbox   messages to the owner. pending -> sent | held (sending is off) | dead after the last retry;
             kind note|alert|reply|brief. While the brief is on, a note waits (for_brief -> in_brief).
    waits    things waiting on the owner (listed and cancelled by `waiting`).
    kv       small state, such as the last ledger row the approval watch has seen.
    digest   things the agent noticed that were not worth a ping; one evening message carries them (core/alwayson/gate.py)
    feedback the owner's "useful" / "not useful" per kind of finding; it sets how readily the agent pings next time
    heartbeat one row per tick (pruned after 8 days): when the agent was awake, and how long it was away
SQLite, not DuckDB: a queue needs many short writes with readers alongside (the console), and DuckDB allows one
writing process per file. The warehouse stays DuckDB.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL, external_id TEXT NOT NULL, session TEXT NOT NULL, kind TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL, not_before TEXT, claimed_at TEXT, run_id INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
  UNIQUE(source, external_id));
CREATE INDEX IF NOT EXISTS events_pending ON events(status, id);
CREATE TABLE IF NOT EXISTS timers (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, kind TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
  session TEXT NOT NULL DEFAULT 'owner', due_at TEXT NOT NULL, repeat TEXT, at_time TEXT, tz TEXT,
  status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, last_fired TEXT);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, first_event INTEGER NOT NULL UNIQUE,
  kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'running', started_at TEXT NOT NULL, ended_at TEXT,
  ai INTEGER NOT NULL DEFAULT 0, summary TEXT);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, idempotency_key TEXT NOT NULL UNIQUE, session TEXT NOT NULL,
  text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
  next_at TEXT NOT NULL, created_at TEXT NOT NULL, sent_at TEXT, channel TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS waits (
  id INTEGER PRIMARY KEY AUTOINCREMENT, what TEXT NOT NULL, ref TEXT, status TEXT NOT NULL DEFAULT 'waiting',
  created_at TEXT NOT NULL, expires_at TEXT);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS digest (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, text TEXT NOT NULL,
  money REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL, sent_at TEXT);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, useful INTEGER NOT NULL, note TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS heartbeat (at TEXT PRIMARY KEY);
"""


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def connect(root: Path | str) -> sqlite3.Connection:
    p = Path(root) / "alwayson.db"
    con = sqlite3.connect(p, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(outbox)")}
    for col, ddl in (("kind", "TEXT NOT NULL DEFAULT 'note'"), ("subject", "TEXT"), ("html", "TEXT")):
        if col not in cols:   # older brand folders: the brief's columns (core/alwayson/brief.py)
            con.execute(f"ALTER TABLE outbox ADD COLUMN {col} {ddl}")
    return con


# ------------------------------------------------------------------ events
def add_event(con, source: str, external_id: str, kind: str, payload: dict | None = None, session: str = "owner",
              not_before: datetime | None = None) -> int | None:
    """Insert one event; a second delivery with the same (source, external_id) is a no-op and returns None."""
    cur = con.execute("INSERT OR IGNORE INTO events(source, external_id, session, kind, payload, created_at, not_before) "
                      "VALUES (?,?,?,?,?,?,?)", (source, str(external_id), session, kind,
                                                 json.dumps(payload or {}, ensure_ascii=False), iso(now()),
                                                 iso(not_before) if not_before else None))
    return cur.lastrowid if cur.rowcount else None


def recover(con) -> int:
    """At start: every claimed row goes back to pending, so a run that died runs again."""
    return con.execute("UPDATE events SET status='pending', claimed_at=NULL WHERE status='claimed'").rowcount


def claim_next(con, at: datetime | None = None) -> sqlite3.Row | None:
    t = iso(at or now())
    con.execute("BEGIN IMMEDIATE")
    try:
        r = con.execute("SELECT * FROM events WHERE status='pending' AND (not_before IS NULL OR not_before <= ?) "
                        "ORDER BY id LIMIT 1", (t,)).fetchone()
        if r:
            con.execute("UPDATE events SET status='claimed', claimed_at=? WHERE id=?", (t, r["id"]))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return r


def claim_session(con, session: str, kind: str, at: datetime | None = None) -> list[sqlite3.Row]:
    """The rest of a session's ready events of the same kind, claimed together (one run answers a burst)."""
    t = iso(at or now())
    con.execute("BEGIN IMMEDIATE")
    try:
        rows = con.execute("SELECT * FROM events WHERE status='pending' AND session=? AND kind=? "
                           "AND (not_before IS NULL OR not_before <= ?) ORDER BY id", (session, kind, t)).fetchall()
        for r in rows:
            con.execute("UPDATE events SET status='claimed', claimed_at=? WHERE id=?", (t, r["id"]))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return rows


def finish(con, ids: list[int], status: str, run_id: int | None = None) -> None:
    con.executemany("UPDATE events SET status=?, run_id=? WHERE id=?", [(status, run_id, i) for i in ids])


def defer(con, ids: list[int], until: datetime) -> None:
    con.executemany("UPDATE events SET status='pending', claimed_at=NULL, not_before=?, attempts=attempts+1 WHERE id=?",
                    [(iso(until), i) for i in ids])


# ------------------------------------------------------------------ runs
def start_run(con, session: str, first_event: int, kind: str) -> int:
    """A replayed run (same first event) reuses its row, so its reply keeps the same outbox key."""
    r = con.execute("SELECT id FROM runs WHERE first_event=?", (first_event,)).fetchone()
    if r:
        con.execute("UPDATE runs SET status='running', started_at=? WHERE id=?", (iso(now()), r["id"]))
        return r["id"]
    return con.execute("INSERT INTO runs(session, first_event, kind, started_at) VALUES (?,?,?,?)",
                       (session, first_event, kind, iso(now()))).lastrowid


def end_run(con, run_id: int, status: str, summary: str = "", ai: bool = False) -> None:
    con.execute("UPDATE runs SET status=?, ended_at=?, summary=?, ai=? WHERE id=?",
                (status, iso(now()), summary[:2000], int(ai), run_id))


def ai_runs_today(con, at: datetime | None = None) -> int:
    day = (at or now()).date().isoformat()
    return con.execute("SELECT COUNT(*) FROM runs WHERE ai=1 AND substr(started_at,1,10)=?", (day,)).fetchone()[0]


# ------------------------------------------------------------------ kv
def get(con, k: str, default: str | None = None) -> str | None:
    r = con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def put(con, k: str, v: str) -> None:
    con.execute("INSERT INTO kv(k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


# ------------------------------------------------------------------ the owner's on/off switch (kv agent_on, on by default)
def is_on(con) -> bool:
    return get(con, "agent_on", "1") != "0"


def set_on(con, on: bool) -> None:
    put(con, "agent_on", "1" if on else "0")
