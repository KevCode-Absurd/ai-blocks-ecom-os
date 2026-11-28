"""The agent's memory store: dated facts and episodes with outcomes, in <brand>/memory/memory.db (SQLite + FTS5).

Design: docs/agent-pack/MEMORY.md. It sits beside the file memory (core/alwayson/memory.py: instructions.md, the
notes index) and never replaces it; that stays the always-loaded core.

    facts     statement, subject (an entity id, or account / brand / owner), kind (preference | constraint | pattern |
              number), value, valid_from, valid_to, superseded_by, status (candidate | active | superseded | retired |
              rejected), source (owner | guide:<name> | meta_change | data | brand_brain | run | reflect), evidence,
              confidence, last used, use count
    episodes  date and time (the account's clock), entity ids, kind (change | proposal | decision | anomaly | sale),
              action, who did it (agent, a person, Meta) and why, the outcome at 1, 3 and 7 days (filled later from
              meta_daily_insights) and a short situation text for search

Writing: remember_fact() decides add / supersede / retire / noop against the valid facts on the same subject and
kind. Owner and agent-guide facts are active at once; anything a run infers is a candidate until the owner confirms.
Reading: working_memory() assembles core memory, today's facts, similar past episodes with outcomes and playbook
cards inside a character budget, each item tagged with its source and date. reflect() is the nightly pass.

    python -m core.memory.agent_memory <brand_folder> backfill
    python -m core.memory.agent_memory <brand_folder> reflect [--today 2026-11-28]
    python -m core.memory.agent_memory <brand_folder> search "budget raise"
    python -m core.memory.agent_memory <brand_folder> working --entities 123,456 --situation "raise budget 25%"

Works offline with FTS5 alone; Gemini embeddings (core/knowledge/embed.py) only rerank episodes when a key exists.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

from core import trace  # the meter: every working-memory read, fact write and nightly reflect is a memory call

KINDS = ("preference", "constraint", "pattern", "number")
STATUSES = ("candidate", "active", "superseded", "retired", "rejected")
ACCOUNT_SUBJECTS = ("account", "brand", "owner")

# Media-buying shorthand and its spelled-out forms. Ranking matches facts on these concepts as well as on words, so
# "cash-on-delivery orders that come back undelivered" finds "COD return-to-origin rate". Generic, never brand facts.
ALIASES = {
    "cod": ("cod", "cash on delivery"), "rto": ("rto", "return to origin", "undelivered", "returned to origin"),
    "roas": ("roas", "return on ad spend"), "be_roas": ("break-even", "break even", "breakeven", "be roas"),
    "cpa": ("cpa", "cost per purchase", "cost per acquisition", "cost per order"), "cac": ("cac", "customer acquisition cost"),
    "aov": ("aov", "average order value", "basket size"), "cogs": ("cogs", "cost of goods", "product cost", "unit cost"),
    "gp": ("gross profit", "gross margin", "poas"), "ltv": ("ltv", "lifetime value", "repeat purchase"),
    "ctr": ("ctr", "click-through", "click through"), "cpm": ("cpm", "cost per thousand", "cost per mille"),
    "budget": ("budget", "daily spend", "spend cap"), "scale": ("scale", "raise", "increase budget", "scaling"),
    "kill": ("kill", "pause", "turn off", "switch off"),
    "stock": ("stock", "inventory", "sold out", "out of stock", "stockout", "in stock", "overstock", "days of cover",
              "restock", "back in stock"),
    "chargeback": ("chargeback", "charge back", "charged back", "disputed payment", "payment dispute"),
    "returns": ("customer return", "returned order", "refund", "reverse pickup"),
    "ndr": ("ndr", "non-delivery report", "failed delivery attempt", "delivery attempt"),
    "shipping": ("shipping", "courier", "shipment", "delivery partner", "logistics", "shiprocket", "delhivery", "shipstation"),
    "postcode": ("pincode", "pin code", "zip", "zip code", "postcode", "postal code"),
}


def concepts(text: str) -> set[str]:
    """The alias concepts a text mentions (see ALIASES)."""
    t = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "
    return {k for k, forms in ALIASES.items() if any(f" {re.sub(r'[^a-z0-9]+', ' ', f).strip()} " in t for f in forms)}
ACTIVE_SOURCES = ("owner", "meta_change", "data", "brand_brain")   # plus guide:<name>; run and reflect -> candidate
HORIZONS = (1, 3, 7)
CANDIDATE_TTL_DAYS = 30
DUPLICATE = 0.9          # similarity at or above which two statements say the same thing
RELATED = 0.6            # similarity at or above which a new statement replaces an old one
PATTERN_MIN = 3          # a pattern seen this many times becomes a candidate fact
MIRROR_EPISODES = 200
DEFAULT_TZ = "Asia/Kolkata"
RETIRE = re.compile(r"^\s*(no longer|not any ?more|forget( that)?|ignore( that)?|stop (saying|assuming)|it is no longer)\b", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id            INTEGER PRIMARY KEY,
    key           TEXT UNIQUE,
    statement     TEXT NOT NULL,
    norm          TEXT NOT NULL,
    subject       TEXT NOT NULL DEFAULT 'account',
    kind          TEXT NOT NULL CHECK (kind IN ('preference','constraint','pattern','number')),
    value         TEXT,
    valid_from    TEXT NOT NULL,
    valid_to      TEXT,
    superseded_by INTEGER REFERENCES facts(id),
    status        TEXT NOT NULL CHECK (status IN ('candidate','active','superseded','retired','rejected')),
    source        TEXT NOT NULL,
    source_by     TEXT,
    evidence      TEXT NOT NULL DEFAULT '[]',
    confidence    REAL NOT NULL DEFAULT 0.7,
    flags         TEXT NOT NULL DEFAULT '{}',
    last_used     TEXT,
    use_count     INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS facts_subject ON facts(subject, kind, status);
CREATE TABLE IF NOT EXISTS episodes (
    id            INTEGER PRIMARY KEY,
    key           TEXT NOT NULL UNIQUE,
    date          TEXT NOT NULL,
    at            TEXT,
    entities      TEXT NOT NULL DEFAULT '',
    level         TEXT,
    campaign_id   TEXT,
    kind          TEXT NOT NULL,
    action        TEXT,
    change_pct    REAL,
    what          TEXT NOT NULL,
    who           TEXT,
    actor_type    TEXT,
    why           TEXT,
    situation     TEXT NOT NULL,
    source        TEXT NOT NULL,
    outcome_level TEXT,
    outcome_ids   TEXT,
    outcome       TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS episodes_date ON episodes(date);
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(statement, subject, content='facts', content_rowid='id',
    tokenize='porter unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(situation, what, why, entities,
    content='episodes', content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
    INSERT INTO facts_fts(rowid, statement, subject) VALUES (new.id, new.statement, new.subject); END;
CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, statement, subject) VALUES ('delete', old.id, old.statement, old.subject); END;
CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE OF statement, subject ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, statement, subject) VALUES ('delete', old.id, old.statement, old.subject);
    INSERT INTO facts_fts(rowid, statement, subject) VALUES (new.id, new.statement, new.subject); END;
CREATE TRIGGER IF NOT EXISTS episodes_ai AFTER INSERT ON episodes BEGIN
    INSERT INTO episodes_fts(rowid, situation, what, why, entities)
    VALUES (new.id, new.situation, new.what, new.why, new.entities); END;
CREATE TRIGGER IF NOT EXISTS episodes_ad AFTER DELETE ON episodes BEGIN
    INSERT INTO episodes_fts(episodes_fts, rowid, situation, what, why, entities)
    VALUES ('delete', old.id, old.situation, old.what, old.why, old.entities); END;
CREATE TRIGGER IF NOT EXISTS episodes_au AFTER UPDATE OF situation, what, why, entities ON episodes BEGIN
    INSERT INTO episodes_fts(episodes_fts, rowid, situation, what, why, entities)
    VALUES ('delete', old.id, old.situation, old.what, old.why, old.entities);
    INSERT INTO episodes_fts(rowid, situation, what, why, entities)
    VALUES (new.id, new.situation, new.what, new.why, new.entities); END;
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS fact_keys (key TEXT PRIMARY KEY, fact_id INTEGER NOT NULL);  -- seen keys that were a noop
"""


# ------------------------------------------------------------------ store
def db_path(root: Path) -> Path:
    return Path(root) / "memory" / "memory.db"


def connect(root: Path) -> sqlite3.Connection:
    p = db_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def _con(root, con):
    return (con, False) if con is not None else (connect(root), True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _day(d) -> str:
    if d is None:
        return date.today().isoformat()
    if isinstance(d, datetime):
        return d.date().isoformat()
    if isinstance(d, date):
        return d.isoformat()
    return str(d)[:10]


def _kv(con, k: str, v: str | None = None) -> str | None:
    if v is None:
        r = con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r["v"] if r else None
    con.execute("INSERT INTO kv(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
    return v


# ------------------------------------------------------------------ text similarity
NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def normalize(text: str) -> str:
    t = (text or "").lower().replace("₹", " ").replace("%", " pct ")
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    t = re.sub(r"[^a-z0-9.\s-]+", " ", t)
    return re.sub(r"\s+", " ", t).strip(" .")


def numbers(text: str) -> set[float]:
    out = set()
    for m in NUM.findall(text or ""):
        try:
            out.add(round(float(m.replace(",", "")), 4))
        except ValueError:
            pass
    return out


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / max(1, len(ta | tb))
    return 0.5 * jac + 0.5 * SequenceMatcher(None, na, nb).ratio()


def _status_for(source: str, status: str | None) -> str:
    if source in ("run", "reflect"):
        return "candidate"            # an inference never becomes a fact without the owner
    if status:
        return status
    return "active" if source in ACTIVE_SOURCES or source.startswith("guide:") else "candidate"


def _authoritative(row) -> bool:
    return row["status"] == "active" and (row["source"] == "owner" or str(row["source"]).startswith("guide:"))


def _metric(value) -> str | None:
    return value.get("metric") if isinstance(value, dict) else None


def _loads(s, default):
    try:
        return json.loads(s) if s else default
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ write API
@trace.meter("memory", "remember_fact")
def remember_fact(root: Path, statement: str, *, source: str, subject: str = "account", kind: str = "preference",
                  value=None, by: str | None = None, evidence: list | None = None, valid_from=None,
                  confidence: float | None = None, status: str | None = None, key: str | None = None,
                  con: sqlite3.Connection | None = None) -> dict:
    """Store one memory, deciding add / supersede / retire / noop. Returns {"decision", "id", "old"}.

    The same-subject check: only valid facts on the same subject and kind are compared. Two facts fill the same slot
    when their value names the same metric (a daily budget, a target ROAS): equal value = noop, other value =
    supersede. Otherwise by normalized text: near-identical with the same numbers = noop, a retire phrase ("no
    longer ...") closes the matching fact, a related statement replaces it. A run's inference never replaces an
    owner or agent-guide fact; it waits beside it as a candidate, flagged."""
    if not source or not str(source).strip():
        raise ValueError("a memory needs its source (owner, guide:<name>, meta_change, data, brand_brain, run, reflect)")
    statement = re.sub(r"\s+", " ", (statement or "").strip())
    if not statement:
        raise ValueError("empty statement")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    con, own = _con(root, con)
    try:
        st = _status_for(source, status)
        vf = _day(valid_from)
        if key:
            hit = con.execute("SELECT id FROM facts WHERE key=? UNION ALL SELECT fact_id FROM fact_keys WHERE key=?",
                              (key, key)).fetchone()
            if hit:
                return {"decision": "noop", "id": hit[0], "old": None}
        same = con.execute("SELECT * FROM facts WHERE subject=? AND kind=? AND status IN ('active','candidate') "
                           "AND valid_to IS NULL ORDER BY id", (subject, kind)).fetchall()
        decision, old = "add", None
        m = _metric(value)
        slot = [r for r in same if m and _metric(_loads(r["value"], None)) == m]
        if slot:
            old = slot[-1]
            decision = "noop" if _loads(old["value"], {}).get("value") == value.get("value") else "supersede"
        else:
            retiring = bool(RETIRE.match(statement))
            probe = RETIRE.sub("", statement) if retiring else statement
            # a fact with its own metric is a different slot: words are compared only with facts that name none
            pool = [r for r in same if not (m and _metric(_loads(r["value"], None)))]
            scored = sorted(((similarity(probe, r["statement"]), r) for r in pool), key=lambda x: -x[0])
            if scored and scored[0][0] >= RELATED:
                s, old = scored[0]
                if retiring:
                    decision = "retire"
                elif s >= DUPLICATE and numbers(statement) == numbers(old["statement"]):
                    decision = "noop"
                else:
                    decision = "supersede"
        flags = {}
        if old is not None and st == "candidate" and old["status"] == "active" and decision != "noop":
            if slot:                      # an inference never moves an active fact; it only refreshes its evidence
                decision = "noop"
            else:                         # a run's guess sits beside the owner's word, never over it
                decision, flags = "add", {"conflicts_with": old["id"]}
        if old is not None and vf < old["valid_from"] and decision == "supersede":
            decision = "add_history"      # an older value arriving late: keep it as history, the newer one stays
        t = _now()
        if decision == "noop":
            ev = sorted(set(_loads(old["evidence"], [])) | set(evidence or []))
            upd = {"evidence": json.dumps(ev), "updated_at": t}
            if old["status"] == "candidate" and st == "active" and not slot:   # the owner said what a run guessed
                upd |= {"status": "active", "source": source, "source_by": by}
            con.execute(f"UPDATE facts SET {', '.join(f'{k}=?' for k in upd)} WHERE id=?", (*upd.values(), old["id"]))
            if key:                       # seen once: the same key is a noop next time, whatever the slot holds then
                con.execute("INSERT OR IGNORE INTO fact_keys(key, fact_id) VALUES (?, ?)", (key, old["id"]))
            return {"decision": "noop", "id": old["id"], "old": None}
        if decision == "retire":
            if key:
                con.execute("INSERT OR IGNORE INTO fact_keys(key, fact_id) VALUES (?, ?)", (key, old["id"]))
            con.execute("UPDATE facts SET status='retired', valid_to=?, updated_at=?, flags=? WHERE id=?",
                        (vf, t, json.dumps({**_loads(old["flags"], {}), "retired_by": source, "why": statement}), old["id"]))
            return {"decision": "retire", "id": old["id"], "old": old["id"]}
        row = {"key": key, "statement": statement, "norm": normalize(statement), "subject": subject, "kind": kind,
               "value": json.dumps(value, ensure_ascii=False) if value is not None else None, "valid_from": vf,
               "status": st, "source": source, "source_by": by, "evidence": json.dumps(sorted(set(evidence or []))),
               "confidence": confidence if confidence is not None else (0.9 if st == "active" else 0.5),
               "flags": json.dumps(flags), "created_at": t, "updated_at": t}
        if decision == "add_history":
            row |= {"status": "superseded", "valid_to": old["valid_from"], "superseded_by": old["id"]}
        fid = con.execute(f"INSERT INTO facts({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                          tuple(row.values())).lastrowid
        if decision == "supersede":
            con.execute("UPDATE facts SET status='superseded', valid_to=?, superseded_by=?, updated_at=? WHERE id=?",
                        (vf, fid, t, old["id"]))
        return {"decision": "supersede" if decision == "supersede" else "add", "id": fid,
                "old": old["id"] if decision in ("supersede", "add_history") else None}
    finally:
        if own:
            con.commit()
            con.close()


def record_episode(root: Path, *, key: str, date, what: str, source: str, kind: str = "change", entities=(),
                   level: str | None = None, campaign_id: str | None = None, action: str | None = None,
                   change_pct: float | None = None, who: str | None = None, actor_type: str | None = None,
                   why: str | None = None, situation: str | None = None, at: str | None = None,
                   outcome_level: str | None = None, outcome_ids=None, outcome: dict | None = None,
                   con: sqlite3.Connection | None = None) -> dict:
    """Insert one dated event, or update it in place when its key is already there (outcomes already filled stay)."""
    if not source:
        raise ValueError("an episode needs its source")
    con, own = _con(root, con)
    try:
        ents = " ".join(str(e) for e in entities if e)
        row = {"date": _day(date), "at": at, "entities": ents, "level": level, "campaign_id": campaign_id, "kind": kind,
               "action": action, "change_pct": change_pct, "what": what, "who": who, "actor_type": actor_type,
               "why": why, "situation": situation or what, "source": source, "outcome_level": outcome_level,
               "outcome_ids": json.dumps(list(outcome_ids)) if outcome_ids else None}
        old = con.execute("SELECT * FROM episodes WHERE key=?", (key,)).fetchone()
        t = _now()
        if old:
            changed = {k: v for k, v in row.items() if old[k] != v}
            if outcome and not _loads(old["outcome"], {}):
                changed["outcome"] = json.dumps(outcome)
            if not changed:
                return {"decision": "same", "id": old["id"]}
            changed["updated_at"] = t
            con.execute(f"UPDATE episodes SET {', '.join(f'{k}=?' for k in changed)} WHERE id=?",
                        (*changed.values(), old["id"]))
            return {"decision": "updated", "id": old["id"]}
        row |= {"key": key, "outcome": json.dumps(outcome or {}), "created_at": t, "updated_at": t}
        eid = con.execute(f"INSERT INTO episodes({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                          tuple(row.values())).lastrowid
        return {"decision": "added", "id": eid}
    finally:
        if own:
            con.commit()
            con.close()


def _set_status(root, fact_id: int, status: str, by: str, why: str, from_status: tuple, con=None) -> dict:
    con, own = _con(root, con)
    try:
        r = con.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
        if r is None:
            raise ValueError(f"no fact {fact_id}")
        if r["status"] not in from_status:
            raise ValueError(f"fact {fact_id} is {r['status']}, not {' or '.join(from_status)}")
        flags = {**_loads(r["flags"], {}), f"{status}_by": by, **({"why": why} if why else {})}
        vt = None if status == "active" else _day(None)
        con.execute("UPDATE facts SET status=?, valid_to=?, flags=?, updated_at=?, confidence=? WHERE id=?",
                    (status, vt, json.dumps(flags, ensure_ascii=False), _now(),
                     max(r["confidence"], 0.9) if status == "active" else r["confidence"], fact_id))
        return dict(con.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone())
    finally:
        if own:
            con.commit()
            con.close()


def confirm(root: Path, fact_id: int, by: str = "owner", con=None) -> dict:
    """The owner confirms a candidate: it becomes an active fact."""
    return _set_status(root, fact_id, "active", by, "", ("candidate",), con)


def reject(root: Path, fact_id: int, by: str = "owner", why: str = "", con=None) -> dict:
    return _set_status(root, fact_id, "rejected", by, why, ("candidate",), con)


def retire(root: Path, fact_id: int, by: str = "owner", why: str = "", con=None) -> dict:
    """No longer true and nothing replaces it. The row stays, closed with valid_to."""
    return _set_status(root, fact_id, "retired", by, why, ("candidate", "active"), con)


def edit(root: Path, fact_id: int, statement: str | None = None, value=None, by: str = "owner", con=None) -> dict:
    """An owner's edit: a new active fact supersedes the old one, so the history is kept."""
    con, own = _con(root, con)
    try:
        r = con.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
        if r is None:
            raise ValueError(f"no fact {fact_id}")
        if r["status"] not in ("active", "candidate"):
            raise ValueError(f"fact {fact_id} is {r['status']}; edit the current one")
        t = _now()
        val = value if value is not None else _loads(r["value"], None)
        if value is None and statement and isinstance(val, dict) and isinstance(val.get("value"), (int, float)):
            new_nums = numbers(statement) - numbers(r["statement"])
            if len(new_nums) == 1:          # the owner changed the number in the words: the value follows
                val = {**val, "value": next(iter(new_nums))}
        src = "owner" if by == "owner" else (by if by.startswith("guide:") else "owner")
        row = {"statement": (statement or r["statement"]).strip(), "subject": r["subject"], "kind": r["kind"],
               "value": json.dumps(val, ensure_ascii=False) if val is not None else None, "valid_from": _day(None),
               "status": "active", "source": src, "source_by": by,
               "evidence": json.dumps(sorted(set(_loads(r["evidence"], [])) | {f"F{fact_id}"})), "confidence": 0.95,
               "flags": json.dumps({"edited_from": fact_id}), "created_at": t, "updated_at": t}
        row["norm"] = normalize(row["statement"])
        fid = con.execute(f"INSERT INTO facts({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                          tuple(row.values())).lastrowid
        con.execute("UPDATE facts SET status='superseded', valid_to=?, superseded_by=?, updated_at=? WHERE id=?",
                    (row["valid_from"], fid, t, fact_id))
        return {"decision": "supersede", "id": fid, "old": fact_id}
    finally:
        if own:
            con.commit()
            con.close()


# ------------------------------------------------------------------ read API
def _fts_query(text: str) -> str | None:
    from core.knowledge.card_retriever import tokens  # noqa: PLC0415
    toks = list(dict.fromkeys(t for t in tokens(text or "") if not t.isdigit() or len(t) >= 6))[:24]
    for k in sorted(concepts(text or "")):     # shorthand finds the spelled-out form and back ("RTO" finds "return-to-origin")
        toks += [re.sub(r"[^a-z0-9]+", " ", f).strip() for f in ALIASES[k]]
    toks = list(dict.fromkeys(t for t in toks if t))
    return " OR ".join('"' + t.replace('"', "") + '"' for t in toks) or None


def history(root: Path, fact_id: int, con=None) -> list[dict]:
    """The supersede chain this fact belongs to, oldest first."""
    con, own = _con(root, con)
    try:
        first = fact_id
        while (p := con.execute("SELECT id FROM facts WHERE superseded_by=? ORDER BY valid_from LIMIT 1", (first,)).fetchone()):
            first = p["id"]
        out, cur, seen = [], first, set()
        while cur and cur not in seen:
            seen.add(cur)
            r = con.execute("SELECT * FROM facts WHERE id=?", (cur,)).fetchone()
            if not r:
                break
            out.append(dict(r))
            cur = r["superseded_by"]
        return out
    finally:
        if own:
            con.close()


def search(root: Path, query: str, limit: int = 20, con=None) -> list[dict]:
    """Facts and episodes that match the words, best first (for the Memory screen)."""
    q = _fts_query(query)
    if not q:
        return []
    con, own = _con(root, con)
    try:
        fs = con.execute("SELECT f.*, bm25(facts_fts) s FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
                         "WHERE facts_fts MATCH ? ORDER BY s LIMIT ?", (q, limit)).fetchall()
        es = con.execute("SELECT e.*, bm25(episodes_fts) s FROM episodes_fts JOIN episodes e ON e.id = episodes_fts.rowid "
                         "WHERE episodes_fts MATCH ? ORDER BY s LIMIT ?", (q, limit)).fetchall()
        out = [{"type": "fact", "score": -r["s"], **{k: r[k] for k in r.keys() if k not in ("s", "norm")}} for r in fs]
        out += [{"type": "episode", "score": -r["s"], **{k: r[k] for k in r.keys() if k != "s"}} for r in es]
        return sorted(out, key=lambda x: -x["score"])[:limit]
    finally:
        if own:
            con.close()


def valid_facts(con, subjects: list[str], today: str) -> list[sqlite3.Row]:
    if not subjects:
        return []
    return con.execute(f"SELECT * FROM facts WHERE status='active' AND subject IN ({','.join('?' * len(subjects))}) "
                       "AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) ORDER BY valid_from DESC, id DESC",
                       (*subjects, today, today)).fetchall()


def _fact_line(con, r) -> str:
    src = r["source"] + (f" ({r['source_by']})" if r["source_by"] and r["source_by"] != r["source"] else "")
    st = r["statement"] if len(r["statement"]) <= 400 else r["statement"][:398].rsplit(" ", 1)[0] + "…"
    line = f"- [F{r['id']} | {src} | since {r['valid_from']}] {st}"
    prev = con.execute("SELECT statement, valid_to FROM facts WHERE superseded_by=? ORDER BY valid_from DESC LIMIT 1",
                       (r["id"],)).fetchone()
    if prev:
        line += f" (replaced, until {prev['valid_to']}: {prev['statement'][:120]})"
    flags = _loads(r["flags"], {})
    if flags.get("contradicted"):
        c = flags["contradicted"]
        line += f" [the data disagrees on {c.get('checked')}: {c.get('metric')} is {c.get('data')}]"
    return line


def outcome_text(o: dict) -> str:
    parts = []
    for h in HORIZONS:
        x = o.get(str(h))
        if not x or x.get("status") != "done":
            continue
        rb, ra = x.get("roas_before"), x.get("roas_after")
        roas = (f"ROAS {rb:.2f} -> {ra:.2f}" if rb is not None and ra is not None else
                f"ROAS after {ra:.2f}" if ra is not None else "no ROAS")
        chg = f" ({x['roas_change_pct']:+.0f}%)" if x.get("roas_change_pct") is not None else ""
        promo = f", {x['promo_days']} sale day(s)" if x.get("promo_days") else ""
        parts.append(f"{h}d: spend/day {x['spend_before']:,.0f} -> {x['spend_after']:,.0f}, purchases "
                     f"{x['purchases_before']:g} -> {x['purchases_after']:g}, {roas}{chg}{promo}")
    if parts:
        return "Outcome " + "; ".join(parts)
    return "Outcome: " + (o.get("status") or "not due yet")


def _episode_line(r) -> str:
    who = f" by {r['who']}" if r["who"] else ""
    why = f" Why: {r['why'][:160]}." if r["why"] else ""
    return (f"- [E{r['id']} | {r['source']} | {r['date']}{who}] {r['what'][:220]}.{why} "
            f"{outcome_text(_loads(r['outcome'], {}))}")


def similar_episodes(con, entities: list[str], situation: str, today: str, k: int = 6, embedder=None) -> list[sqlite3.Row]:
    """Past episodes ranked by FTS rank on the situation text, entity match and recency (and meaning, if embeddings)."""
    cand: dict[int, dict] = {}
    q = _fts_query(situation)
    if q:
        rows = con.execute("SELECT e.*, bm25(episodes_fts) s FROM episodes_fts JOIN episodes e ON e.id = episodes_fts.rowid "
                           "WHERE episodes_fts MATCH ? AND e.date <= ? ORDER BY s LIMIT 150", (q, today)).fetchall()
        for e in entities:      # the same words inside this entity's own history, which the account-wide top may miss
            rows += con.execute("SELECT e.*, bm25(episodes_fts) s FROM episodes_fts JOIN episodes e ON e.id = episodes_fts.rowid "
                                "WHERE episodes_fts MATCH ? AND e.date <= ? AND (' ' || e.entities || ' ' LIKE ? "
                                "OR e.campaign_id = ?) ORDER BY s LIMIT 60", (q, today, f"% {e} %", e)).fetchall()
        top = max((-r["s"] for r in rows), default=1.0) or 1.0
        for r in rows:
            cand[r["id"]] = {"row": r, "fts": max(0.0, -r["s"]) / top}
    for e in entities:
        for r in con.execute("SELECT * FROM episodes WHERE (' ' || entities || ' ' LIKE ? OR campaign_id = ?) AND date <= ? "
                             "ORDER BY date DESC LIMIT 60", (f"% {e} %", e, today)).fetchall():
            cand.setdefault(r["id"], {"row": r, "fts": 0.0})
    if not cand:
        return []
    t0 = date.fromisoformat(today)
    ents = set(entities)
    for c in cand.values():
        r = c["row"]
        mine = set(r["entities"].split()) | ({r["campaign_id"]} if r["campaign_id"] else set())
        days = max(0, (t0 - date.fromisoformat(r["date"])).days)
        has_out = any((v or {}).get("status") == "done" for v in _loads(r["outcome"], {}).values() if isinstance(v, dict))
        c["score"] = 0.5 * c["fts"] + 0.6 * bool(ents & mine) + 0.2 * math.exp(-days / 120) + 0.1 * has_out
    ranked = sorted(cand.values(), key=lambda c: -c["score"])
    if embedder is not None and situation:
        head = ranked[:40]
        vecs = embedder.embed([c["row"]["situation"] for c in head])
        qv = embedder.embed([situation], task="RETRIEVAL_QUERY") if vecs is not None else None
        if qv is not None:
            for c, v in zip(head, vecs):
                c["score"] += 0.3 * float(v @ qv[0])
            ranked = sorted(head, key=lambda c: -c["score"]) + ranked[40:]
    return [c["row"] for c in ranked[:k]]


def _embedder(root: Path, use: bool | None):
    if use is False:
        return None
    try:
        from core.knowledge.embed import Embedder  # noqa: PLC0415
        e = Embedder(cache=Path(root) / "memory" / ".embeddings.json")
        return e if e.key else None
    except Exception:  # noqa: BLE001  (no httpx, no key: FTS alone)
        return None


def _cards(root: Path, situation: str, k: int = 4) -> list[dict]:
    from core.knowledge.card_outcomes import load_outcomes  # noqa: PLC0415
    from core.knowledge.card_retriever import Retriever, load_cards_for  # noqa: PLC0415
    bp = Path(root) / "brand_brain.json"
    brain = _loads(bp.read_text(encoding="utf-8"), {}) if bp.exists() else {}
    r = Retriever(load_cards_for(root), brain, outcomes=load_outcomes(root), embedder=None)
    return r.search(situation)[:k]


@trace.meter("memory", "working_memory")
def working_memory(root: Path, entities: list[str] | None = None, situation: str = "", today=None,
                   budget_chars: int = 6000, cards: bool = True, use_embeddings: bool | None = None,
                   episodes_k: int = 6) -> str:
    """The memory block for one AI run, in this order: core memory, facts valid today (these entities, then the
    account), the most similar past episodes with outcomes, playbook cards for the situation. Within budget_chars:
    core memory always goes in (cut if it alone is over); later sections drop their last items first."""
    from core.alwayson import memory as filemem  # noqa: PLC0415
    root = Path(root)
    entities = [str(e).strip() for e in (entities or []) if str(e).strip()]
    td = _day(today)
    core = filemem.context(root).strip()
    try:      # what failed, what was slow, what it cost (core/observe.py), when it fits in half the budget
        from core import observe  # noqa: PLC0415
        tc = observe.trace_context(root)
        if tc and len(core) + len(tc) + 2 <= budget_chars // 2:
            core = f"{core}\n\n{tc}" if core else tc
    except Exception:  # noqa: BLE001
        pass
    out = ["## Core memory (standing instructions and notes index)", core[:max(200, budget_chars - 200)]]
    used = sum(len(x) + 1 for x in out)

    def section(title: str, lines: list[str], share: float = 1.0) -> list[str]:
        """Up to `share` of what is left of the budget (the last section takes the rest; unused share rolls on)."""
        nonlocal used
        limit = used + share * max(0, budget_chars - used)
        kept = []
        head = len(title) + 2
        for ln in lines:
            if used + head + len(ln) + 1 > min(limit, budget_chars):
                break
            kept.append(ln)
            used += len(ln) + 1
        if kept:
            used += head
            out.extend(["", title, *kept])
        return kept

    con = connect(root)
    try:
        ent_rows = valid_facts(con, entities, td)
        acc_rows = valid_facts(con, list(ACCOUNT_SUBJECTS), td)
        acc_rows = [r for r in acc_rows if r["subject"] not in entities]
        if situation:      # the account's facts closest to today's situation first, so a tight budget keeps them
            from core.knowledge.card_retriever import tokens  # noqa: PLC0415
            q, qc = set(tokens(situation)), concepts(situation)
            acc_rows = sorted(acc_rows, key=lambda r: -(len(q & set(tokens(r["statement"])))
                                                        + 2 * len(qc & concepts(r["statement"]))))
        frows = [*ent_rows, *acc_rows]
        kept = section("## Facts valid today (source | since); the entities in today's decision first, then the account",
                       [_fact_line(con, r) for r in frows], share=0.45)
        if kept:
            ids = [r["id"] for r in frows[:len(kept)]]
            con.execute(f"UPDATE facts SET use_count = use_count + 1, last_used = ? WHERE id IN ({','.join('?' * len(ids))})",
                        (td, *ids))
            con.commit()
        eps = similar_episodes(con, entities, situation, td, k=episodes_k, embedder=_embedder(root, use_embeddings))
        section("## Similar past episodes (what happened next; windows compare the same number of days before)",
                [_episode_line(r) for r in eps], share=0.7 if cards and situation else 1.0)
    finally:
        con.close()
    if cards and situation:
        try:
            hits = _cards(root, situation)
        except Exception:  # noqa: BLE001  (no library in a bare folder)
            hits = []
        section("## Playbook cards for this situation", [f"- [{c['id']} | card | {c.get('platform_era', '')}] {c['title']}: "
                                                         f"{c['claim'][:240]}" for c in hits])
    return "\n".join(out)


# ------------------------------------------------------------------ warehouse helpers
def _tz(root: Path):
    from zoneinfo import ZoneInfo  # noqa: PLC0415
    name = DEFAULT_TZ
    try:
        from core.engine.tuning import Tuning  # noqa: PLC0415
        name = Tuning(root).get("alwayson.timezone", "") or DEFAULT_TZ
    except Exception:  # noqa: BLE001
        pass
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return ZoneInfo(DEFAULT_TZ)


def _warehouse(root: Path):
    p = Path(root) / "warehouse.duckdb"
    if not p.exists():
        return None
    import duckdb  # noqa: PLC0415
    try:
        return duckdb.connect(str(p), read_only=True)
    except Exception:  # noqa: BLE001  (busy: the next run tries again)
        return None


def _tables(w) -> set[str]:
    return {r[0] for r in w.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main'").fetchall()}


class Daily:
    """meta_daily_insights, one row per entity and day (the entity's usual attribution setting wins a day with two)."""

    def __init__(self, w):
        import pandas as pd  # noqa: PLC0415
        self.ok = w is not None and "meta_daily_insights" in _tables(w)
        self.by: dict = {}
        self.names: dict = {}
        self.promo: set = set()
        self.last = None
        if not self.ok:
            return
        d = w.execute("SELECT date, level, entity_id, entity_name, campaign_id, attribution_setting, "
                      "CAST(spend AS DOUBLE) spend, COALESCE(purchases, 0) purchases, "
                      "CAST(COALESCE(purchase_value, 0) AS DOUBLE) purchase_value, is_promo_day "
                      "FROM meta_daily_insights WHERE attribution_setting <> 'incrementality'").df()
        if d.empty:
            self.ok = False
            return
        d["date"] = pd.to_datetime(d["date"]).dt.date
        n = d.groupby(["level", "entity_id", "attribution_setting"]).size().rename("n").reset_index()
        d = d.merge(n, on=["level", "entity_id", "attribution_setting"])
        d = d.sort_values("n", ascending=False).drop_duplicates(["level", "entity_id", "date"])
        self.last = d["date"].max()
        self.promo = set(d.loc[d.is_promo_day.astype(bool), "date"])
        for (lv, eid), g in d.groupby(["level", "entity_id"]):
            self.by[(lv, str(eid))] = g.set_index("date")[["spend", "purchases", "purchase_value"]]
        names = d.dropna(subset=["entity_name"]).drop_duplicates(["level", "entity_id"], keep="first")
        for r in names.itertuples():
            cid = None if r.campaign_id is None or pd.isna(r.campaign_id) else str(r.campaign_id)
            self.names[str(r.entity_id)] = (r.level, r.entity_name, cid)

    def outcome(self, level: str, ids: list[str], day: date, h: int) -> dict | None:
        """Per-day spend, total purchases and ROAS for the h days before the change day and the h days after it.
        None while the data does not cover the after window yet."""
        if not self.ok or self.last is None or self.last < day + timedelta(days=h):
            return None
        frames = [self.by[(level, str(i))] for i in ids if (level, str(i)) in self.by]
        if not frames:
            return {"status": "no data", "level": level}
        import pandas as pd  # noqa: PLC0415
        g = pd.concat(frames).groupby(level=0).sum()
        b0, b1, a0, a1 = day - timedelta(days=h), day - timedelta(days=1), day + timedelta(days=1), day + timedelta(days=h)
        bw, aw = g[(g.index >= b0) & (g.index <= b1)], g[(g.index >= a0) & (g.index <= a1)]
        roas = lambda w: round(float(w.purchase_value.sum() / w.spend.sum()), 2) if w.spend.sum() > 0 else None  # noqa: E731
        rb, ra = roas(bw), roas(aw)
        return {"status": "done", "level": level, "window_before": [str(b0), str(b1)], "window_after": [str(a0), str(a1)],
                "spend_before": round(float(bw.spend.sum()) / h, 2), "spend_after": round(float(aw.spend.sum()) / h, 2),
                "purchases_before": round(float(bw.purchases.sum()), 2), "purchases_after": round(float(aw.purchases.sum()), 2),
                "roas_before": rb, "roas_after": ra,
                "roas_change_pct": round((ra - rb) / rb * 100, 1) if rb and ra is not None else None,
                "promo_days": sum(1 for i in range(-h, h + 1) if day + timedelta(days=i) in self.promo)}


def fill_outcomes(con, daily: Daily, only_due: bool = True) -> int:
    """Fill every 1, 3 and 7 day outcome whose window the data now covers. Returns how many were filled."""
    n = 0
    for r in con.execute("SELECT id, date, outcome_level, outcome_ids, outcome FROM episodes "
                         "WHERE outcome_level IS NOT NULL").fetchall():
        o = _loads(r["outcome"], {})
        if all(str(h) in o for h in HORIZONS) and only_due:
            continue
        ids = _loads(r["outcome_ids"], [])
        changed = False
        for h in HORIZONS:
            if str(h) in o:
                continue
            x = daily.outcome(r["outcome_level"], ids, date.fromisoformat(r["date"]), h)
            if x is not None:
                o[str(h)] = x
                changed = True
                n += 1
        if changed:
            con.execute("UPDATE episodes SET outcome=?, updated_at=? WHERE id=?", (json.dumps(o), _now(), r["id"]))
    return n


# ------------------------------------------------------------------ backfill
BUDGET_EVENTS = {"Campaign budget updated": "campaign", "Ad set budget updated": "adset"}
CREATED = {"Campaign created": "campaign", "Ad set created": "adset"}
STATUS_EVENTS = {"Campaign status updated": "campaign", "Ad set status updated": "adset", "Ad status updated": "ad"}
OFF = {"inactive", "paused", "campaign paused", "adset paused", "off"}
GONE = {"deleted", "archived"}


def _money(v) -> tuple[float | None, str, bool]:
    """'17500.0 INR Per day' -> (17500.0, 'INR', per_day)."""
    s = str(v or "")
    m = re.search(r"(-?\d[\d,]*(?:\.\d+)?)\s*([A-Z]{3})?", s)
    if not m:
        return None, "", False
    return float(m.group(1).replace(",", "")), m.group(2) or "", "day" in s.lower() or "daily" in s.lower()


def _fmt(x: float, cur: str) -> str:
    return f"{cur + ' ' if cur else ''}{x:,.0f}"


def _actor_type(name: str | None, app: str | None) -> str:
    n = (name or "").strip().lower()
    if n == "meta" or (not n and not app):
        return "meta"
    if re.search(r"agent|api|automation|ai blocks", f"{n} {app or ''}".lower()):
        return "agent"
    return "person"


def _chain(rows: list, old_i: int, new_i: int) -> list:
    """Changes logged in the same minute, put in the order they happened: each one's old value is the last one's new."""
    if len(rows) < 2:
        return rows
    news = {r[new_i] for r in rows}
    first = next((r for r in rows if r[old_i] not in news), rows[0])
    out, rest = [first], [r for r in rows if r is not first]
    while rest:
        nxt = next((r for r in rest if r[old_i] == out[-1][new_i]), rest[0])
        out.append(nxt)
        rest.remove(nxt)
    return out


def _in_order(rows: list) -> list:
    """meta_activity_log rows (sorted by time) with each minute's changes to one object chained (_chain)."""
    out, i = [], 0
    while i < len(rows):
        j = i
        while j < len(rows) and rows[j][1] == rows[i][1]:
            j += 1
        buckets: dict = {}
        for r in rows[i:j]:
            buckets.setdefault((r[5], r[8]), []).append(r)        # object id, change type
        for b in buckets.values():
            out.extend(_chain(b, 9, 10))
        i = j
    return out


def _activity(w, daily: Daily) -> tuple[list[dict], list[dict]]:
    """Episodes and budget facts from meta_activity_log (already in the account's clock time)."""
    if "meta_activity_log" not in _tables(w):
        return [], []
    rows = w.execute("SELECT row_key, event_time, event_type, actor_name, application_name, object_id, object_name, "
                     "campaign_id, change_type, old_value, new_value FROM meta_activity_log "
                     "ORDER BY event_time, row_key").fetchall()
    rows = _in_order(rows)
    eps, facts, last_status, ad_groups = [], [], {}, {}

    def camp_of(level, oid, cid):
        if cid:
            return str(cid)
        n = daily.names.get(str(oid))
        return n[2] if n and n[2] else (str(oid) if level == "campaign" else None)

    def promo_note(d: date) -> str:
        return " during a sale" if d in daily.promo else ""

    for rk, ts, et, actor, app, oid, oname, cid, ctype, old, new in rows:
        d, at = ts.date(), ts.isoformat(timespec="minutes")
        who, atype = actor or "Meta", _actor_type(actor, app)
        oid = str(oid) if oid is not None else None
        name = oname or (daily.names.get(oid) or (None, oid))[1]
        if et in BUDGET_EVENTS or (et in CREATED and new and _money(new)[0]):
            level = BUDGET_EVENTS.get(et) or CREATED[et]
            nv, cur, per_day = _money(new)
            ov = _money(old)[0] if et in BUDGET_EVENTS else None
            if nv is None:
                continue
            kind = "daily budget" if per_day else "budget"
            facts.append({"key": f"meta:{rk}", "subject": oid, "valid_from": d, "by": who,
                          "statement": f"{level.replace('adset', 'ad set').capitalize()} '{name}' ({oid}) {kind} is {_fmt(nv, cur)}",
                          "value": {"metric": "daily_budget" if per_day else "budget", "value": nv, "currency": cur}})
            if et in CREATED:
                action, pct = "launch", None
                what = f"{who} launched {level.replace('adset', 'ad set')} '{name}' at {_fmt(nv, cur)}/day"
            else:
                pct = round((nv - ov) / ov * 100, 1) if ov else None
                action = "budget_up" if ov is None or nv > ov else "budget_down" if nv < ov else "budget_same"
                verb = "raised" if action == "budget_up" else "cut" if action == "budget_down" else "set"
                what = (f"{who} {verb} the {kind} of {level.replace('adset', 'ad set')} '{name}' from "
                        f"{_fmt(ov, cur) if ov is not None else '?'} to {_fmt(nv, cur)}"
                        + (f" ({pct:+.0f}%)" if pct is not None else ""))
            size = "" if pct is None else (" big raise over 20%" if pct > 20 else " raise up to 20%" if pct > 0 else
                                           " cut")
            eps.append({"key": f"meta:{rk}", "date": d, "at": at, "entities": [oid], "level": level,
                        "campaign_id": camp_of(level, oid, cid), "kind": "change", "action": action, "change_pct": pct,
                        "what": what, "who": who, "actor_type": atype, "source": "meta_change",
                        "situation": f"{action.replace('_', ' ')}{size} budget {level} {name}{promo_note(d)}",
                        "outcome_level": level, "outcome_ids": [oid]})
            continue
        if et in CREATED:
            level = CREATED[et]
            eps.append({"key": f"meta:{rk}", "date": d, "at": at, "entities": [oid], "level": level,
                        "campaign_id": camp_of(level, oid, cid), "kind": "change", "action": "launch",
                        "what": f"{who} created {level.replace('adset', 'ad set')} '{name}'", "who": who, "actor_type": atype,
                        "source": "meta_change", "situation": f"launch new {level} {name}{promo_note(d)}",
                        "outcome_level": level, "outcome_ids": [oid]})
            continue
        if et in STATUS_EVENTS and ctype == "run_status":
            level = STATUS_EVENTS[et]
            nv, ov = str(new or "").strip(), str(old or "").strip()
            if nv.lower() == "pending process" or not nv:
                continue
            prev = last_status.get(oid) or (ov if ov.lower() != "pending process" else None)
            last_status[oid] = nv
            if prev and prev.lower() == nv.lower():
                continue
            n = nv.lower()
            action = ("delete" if n in GONE else "pause" if n in OFF else
                      "reactivate" if prev and prev.lower() in OFF else "activate" if n == "active" else None)
            if action is None:
                continue
            if level == "ad":    # ads switched together: one episode per person, campaign, day and action
                c = camp_of(level, oid, cid)
                g = ad_groups.setdefault((who, c, d, action), {"ids": [], "names": [], "at": at, "rk": rk, "atype": atype})
                g["ids"].append(oid)
                g["names"].append(name)
                continue
            verb = {"pause": "paused", "delete": "deleted", "reactivate": "turned back on", "activate": "turned on"}[action]
            eps.append({"key": f"meta:{rk}", "date": d, "at": at, "entities": [oid], "level": level,
                        "campaign_id": camp_of(level, oid, cid), "kind": "change", "action": action,
                        "what": f"{who} {verb} {level.replace('adset', 'ad set')} '{name}'", "who": who, "actor_type": atype,
                        "source": "meta_change", "situation": f"{action} {level} {name}{promo_note(d)}",
                        "outcome_level": level, "outcome_ids": [oid]})
    for (who, c, d, action), g in ad_groups.items():
        cname = (daily.names.get(c) or (None, c))[1] if c else "?"
        verb = {"pause": "paused", "delete": "deleted", "reactivate": "turned back on", "activate": "turned on"}[action]
        names = ", ".join(sorted(set(str(x) for x in g["names"] if x))[:3])
        eps.append({"key": f"meta:ads:{g['rk']}", "date": d, "at": g["at"], "entities": sorted(set(g["ids"])) + ([c] if c else []),
                    "level": "ad", "campaign_id": c, "kind": "change", "action": f"ads_{action}",
                    "what": f"{who} {verb} {len(set(g['ids']))} ad(s) in campaign '{cname}' ({names})", "who": who,
                    "actor_type": g["atype"], "source": "meta_change",
                    "situation": f"ads {action} creative in campaign {cname}{promo_note(d)}",
                    "outcome_level": "campaign" if c else "ad", "outcome_ids": [c] if c else sorted(set(g["ids"]))})
    return eps, facts


def _ledger(w, daily: Daily, tz) -> list[dict]:
    """One episode per ticket: what was proposed and why, what the validators said, the decision and who made it."""
    if "decision_ledger" not in _tables(w):
        return []
    rows = w.execute("SELECT seq, ticket_id, event_type, actor, CAST(payload AS VARCHAR), created_at FROM decision_ledger "
                     "WHERE event_type IN ('proposed','validated','blocked','approved','rejected','executed','rolled_back') "
                     "ORDER BY seq").fetchall()
    t: dict[str, dict] = {}
    for seq, tid, ev, actor, pl, at in rows:
        p = _loads(pl, {})
        x = t.setdefault(tid, {"events": [], "first": at, "proposal": None, "proposer": None})
        x["events"].append((ev, actor, p, at))
        if ev == "proposed":
            x["proposal"], x["proposer"] = p, actor
    out = []
    for tid, x in t.items():
        p = x["proposal"] or next((e[2] for e in x["events"] if e[0] == "approved"), {}) or {}
        local = x["first"].replace(tzinfo=timezone.utc).astimezone(tz)
        d = local.date()
        decision = next(((e[0], e[1], e[2]) for e in reversed(x["events"])
                         if e[0] in ("approved", "rejected", "executed", "rolled_back")), None)
        blocked = [c.get("rule") for e in x["events"] if e[0] == "blocked" for c in e[2].get("checks", [])
                   if c.get("status") == "BLOCK"]
        action = str(p.get("action", "")) or "change"
        name = p.get("entity_name") or p.get("entity_id") or "the account"
        eid = str(p.get("entity_id") or "")
        level = {"ad_set": "adset"}.get(str(p.get("level", "")), str(p.get("level", "")))
        numeric = eid.isdigit() and level in ("campaign", "adset", "ad")
        cur, new = p.get("current_daily_budget"), p.get("proposed_daily_budget")
        try:
            pct = round((float(new) - float(cur)) / float(cur) * 100, 1) if cur and new and float(cur) else None
        except (TypeError, ValueError):
            pct = None
        by = x["proposer"] or (decision[1] if decision else "owner")
        owner_control = tid.startswith("OC-")
        what = (f"{decision[1]} pressed {action} on {level or 'the'} '{name}' in the console" if owner_control and decision else
                f"{by} proposed {action.replace('_', ' ')} on '{str(name)[:120]}'" + (f" ({pct:+.0f}% budget)" if pct else ""))
        if blocked:
            what += f"; blocked by {', '.join(b for b in blocked if b)}"
        if decision and not owner_control:
            what += f"; {decision[0]} by {decision[1]}"
        elif not decision and not blocked:
            what += "; no decision yet"
        why = (decision[2].get("why") if decision and decision[0] == "rejected" else None) or p.get("why") or \
            p.get("decision_rule") or p.get("counterfactual")
        out.append({"key": f"ledger:{tid}", "date": d, "at": local.isoformat(timespec="minutes"),
                    "entities": [eid] if eid else [], "level": level or "account",
                    "campaign_id": eid if level == "campaign" and numeric else None,
                    "kind": "decision" if owner_control else "proposal", "action": action, "change_pct": pct,
                    "what": what, "who": decision[1] if owner_control and decision else by,
                    "actor_type": "owner" if owner_control else "agent", "why": str(why)[:600] if why else None,
                    "source": "ledger",
                    "situation": f"{action.replace('_', ' ')} {level} {name} "
                                 f"{decision[0] if decision else 'blocked' if blocked else 'open'} {tid}",
                    "outcome_level": level if numeric else "account", "outcome_ids": [eid] if numeric else ["account"]})
    return out


def _note_facts(root: Path) -> list[dict]:
    out = []
    for p in sorted((Path(root) / "memory" / "notes").glob("*.md")):
        t = p.read_text(encoding="utf-8")
        saved = re.search(r"\(saved (\d{4}-\d{2}-\d{2})\)", t)
        body = [ln for ln in t.splitlines() if ln.strip() and not ln.startswith("# ") and not ln.startswith("(saved ")]
        text = " ".join(body).strip()
        if text:
            out.append({"key": f"note:{p.name}", "statement": text[:1000], "kind": _guess_kind(text),
                        "valid_from": saved.group(1) if saved else None, "source": "owner", "by": "notes",
                        "evidence": [f"memory/notes/{p.name}"]})
    return out


def _guess_kind(text: str) -> str:
    t = text.lower()
    if re.search(r"\b(never|always|must|do not|don't|only|no more than|at most|cap)\b", t):
        return "constraint"
    if re.search(r"\d", t) and re.search(r"roas|cpa|budget|%|rate|share|aov|margin|cost", t):
        return "number"
    return "preference"


def _expert_facts(root: Path) -> list[dict]:
    """Confirmed expert inputs (owner interview answers, bias-audit rules the owner confirmed) are owner facts."""
    try:
        from core.expert import state  # noqa: PLC0415
        rows = state(Path(root))
    except Exception:  # noqa: BLE001
        return []
    out = []
    kinds = {"rule": "constraint", "preference": "preference", "correction": "constraint"}
    for e in rows:
        if e.get("status") != "confirmed":
            continue
        s = e.get("structured") or {}
        text = s.get("claim") or s.get("title") or e.get("raw") or ""
        if not text.strip():
            continue
        conf = next((h for h in reversed(e.get("history") or []) if h.get("status") == "confirmed"), {})
        by = conf.get("by") or e.get("by") or "owner"
        src = "owner" if by == "owner" else (by if str(by).startswith("guide:") else "owner")
        kind = kinds.get(e.get("type"), "number" if re.search(r"\d", text) else "constraint")
        why = f" Owner's words: {conf['why']}" if conf.get("why") else ""
        out.append({"key": f"expert:{e['id']}", "statement": (text.strip() + why)[:1200], "kind": kind,
                    "valid_from": (conf.get("at") or e.get("at") or "")[:10] or None, "source": src,
                    "by": f"expert {e['id']}, drafted by {e.get('by')}, confirmed by {by}", "evidence": [f"expert:{e['id']}"]})
    return out


LABELS = {"target_roas": "Break-even (target) ROAS", "target_mer": "Target MER", "cod_rto_pct": "COD return-to-origin rate, %",
          "flat_fulfillment_cost": "Fulfilment cost per order", "payment_gateway_fee_pct": "Payment gateway fee, %",
          "max_daily_spend": "Maximum account spend per day", "max_scale_pct_48h": "Maximum budget raise in 48 hours, %",
          "kill_floor_cpa_multiple": "Kill floor, multiple of target CPA", "autonomy_level": "Autonomy level"}


def _brain_facts(root: Path) -> list[dict]:
    """The brand brain's economics and guardrails as dated number facts (a later change supersedes the slot)."""
    p = Path(root) / "brand_brain.json"
    if not p.exists():
        return []
    b = _loads(p.read_text(encoding="utf-8"), {})
    vf = str(b.get("updated_at") or "")[:10] or None
    out = []
    from core.engine import post_purchase as pp  # noqa: PLC0415
    on = pp.state(pp.for_brand(root))
    for sect in ("economics", "guardrails"):
        for k, v in (b.get(sect) or {}).items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            if k == "cod_rto_pct" and not on["cod_rto"]:   # the brand switched COD returns-to-origin off: no such fact
                continue
            out.append({"statement": f"{LABELS.get(k, k.replace('_', ' ').capitalize())} is {v:g}", "kind": "number",
                        "value": {"metric": k, "value": v}, "valid_from": vf, "source": "brand_brain",
                        "by": f"brand_brain.json {sect}", "evidence": [f"brand_brain.json:{sect}.{k}"]})
    g = Path(root) / "goal.yaml"
    if g.exists():
        import yaml  # noqa: PLC0415
        y = yaml.safe_load(g.read_text(encoding="utf-8")) or {}
        goal = y.get("goal") or {}
        if goal.get("label") or goal.get("name"):
            src = "owner" if y.get("set_by") == "owner" else "data"
            why = f": {y['why']}" if y.get("why") else ""
            pr = ", then ".join(goal.get("priority") or [])
            out.append({"statement": f"The business goal is {goal.get('label') or goal.get('name')}"
                                     + (f" (priority {pr})" if pr else "") + why,
                        "kind": "preference", "value": {"metric": "goal", "value": goal.get("name")},
                        "valid_from": str(y.get("set_at") or "")[:10] or None, "source": src, "by": "goal.yaml",
                        "evidence": ["goal.yaml"]})
    return out


def _rejection_facts(root: Path) -> list[dict]:
    try:
        from core.learn.rejections import classify, rejections  # noqa: PLC0415
        rows = rejections(Path(root))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in rows:
        if not r.get("why"):
            continue
        pid, _ = classify(r["why"], r["action"])
        out.append({"key": f"rejection:{r['ticket_id']}", "kind": "preference", "valid_from": r["at"][:10],
                    "statement": f"The owner said no to '{r['action']}' on '{r['entity']}' ({pid.replace('_', ' ')}): {r['why']}",
                    "source": "run", "by": "rejection pattern", "evidence": [f"ticket:{r['ticket_id']}"],
                    "subject": str(r.get("ticket", {}).get("entity_id") or "account")})
    return out


def backfill(root: Path, today=None) -> dict:
    """Seed memory from what the brand already has. Safe to run again: every row has a stable key."""
    root = Path(root)
    con = connect(root)
    w = _warehouse(root)
    out = {"episodes_added": 0, "episodes_updated": 0, "facts_added": 0, "facts_superseded": 0, "facts_noop": 0}
    try:
        daily = Daily(w)
        eps, bfacts = (_activity(w, daily) if w is not None else ([], []))
        eps += _ledger(w, daily, _tz(root)) if w is not None else []
        for e in eps:
            r = record_episode(root, con=con, **e)
            out["episodes_" + {"added": "added", "updated": "updated", "same": "updated"}[r["decision"]]] += r["decision"] != "same"
        facts = [*bfacts, *_brain_facts(root), *_note_facts(root), *_expert_facts(root), *_rejection_facts(root)]
        facts.sort(key=lambda f: str(f.get("valid_from") or ""))
        for f in facts:
            r = remember_fact(root, f["statement"], source=f.get("source", "meta_change"), subject=f.get("subject") or "account",
                              kind=f.get("kind", "number"), value=f.get("value"), by=f.get("by"),
                              evidence=f.get("evidence") or [f["key"]] if f.get("key") else f.get("evidence"),
                              valid_from=f.get("valid_from") or _day(today), key=f.get("key"), con=con)
            out["facts_" + {"add": "added", "supersede": "superseded", "noop": "noop", "retire": "noop"}[r["decision"]]] += 1
        out["outcomes_filled"] = fill_outcomes(con, daily)
        con.commit()
        out |= counts(con)
        return out
    finally:
        con.close()
        if w is not None:
            w.close()


def counts(con) -> dict:
    q = lambda s: con.execute(s).fetchone()[0]  # noqa: E731
    return {"facts_active": q("SELECT COUNT(*) FROM facts WHERE status='active'"),
            "candidates": q("SELECT COUNT(*) FROM facts WHERE status='candidate'"),
            "facts_superseded_total": q("SELECT COUNT(*) FROM facts WHERE status='superseded'"),
            "episodes": q("SELECT COUNT(*) FROM episodes"),
            "episodes_with_outcomes": q("SELECT COUNT(*) FROM episodes WHERE outcome LIKE '%\"done\"%'"),
            "promoted_patterns": q("SELECT COUNT(*) FROM facts WHERE source='reflect' AND kind='pattern' "
                                   "AND status IN ('candidate','active')")}


# ------------------------------------------------------------------ reflect
def merge_duplicates(con, today: str) -> int:
    n = 0
    rows = con.execute("SELECT * FROM facts WHERE status='active' AND valid_to IS NULL ORDER BY subject, kind, id").fetchall()
    gone: set[int] = set()
    for i, a in enumerate(rows):
        if a["id"] in gone:
            continue
        for b in rows[i + 1:]:
            if b["id"] in gone or (b["subject"], b["kind"]) != (a["subject"], a["kind"]):
                continue
            ma, mb = _metric(_loads(a["value"], None)), _metric(_loads(b["value"], None))
            same = (ma and ma == mb and _loads(a["value"], {}).get("value") == _loads(b["value"], {}).get("value")) or (
                not ma and not mb and similarity(a["statement"], b["statement"]) >= DUPLICATE
                and numbers(a["statement"]) == numbers(b["statement"]))
            if not same:
                continue
            keep, drop = (a, b) if _authoritative(a) or not _authoritative(b) else (b, a)
            ev = sorted(set(_loads(keep["evidence"], [])) | set(_loads(drop["evidence"], [])) | {f"F{drop['id']}"})
            con.execute("UPDATE facts SET evidence=?, use_count=use_count+?, updated_at=? WHERE id=?",
                        (json.dumps(ev), drop["use_count"], _now(), keep["id"]))
            con.execute("UPDATE facts SET status='superseded', valid_to=?, superseded_by=?, updated_at=?, flags=? WHERE id=?",
                        (today, keep["id"], _now(), json.dumps({**_loads(drop["flags"], {}), "merged_into": keep["id"]}),
                         drop["id"]))
            gone.add(drop["id"])
            n += 1
            if drop["id"] == a["id"]:
                break
    return n


def expire_candidates(con, today: str) -> int:
    cut = (date.fromisoformat(today) - timedelta(days=CANDIDATE_TTL_DAYS)).isoformat()
    rows = con.execute("SELECT id, flags FROM facts WHERE status='candidate' AND substr(created_at,1,10) < ?", (cut,)).fetchall()
    for r in rows:
        con.execute("UPDATE facts SET status='retired', valid_to=?, flags=?, updated_at=? WHERE id=?",
                    (today, json.dumps({**_loads(r["flags"], {}), "retired_by": "reflect",
                                        "why": f"never confirmed in {CANDIDATE_TTL_DAYS} days"}), _now(), r["id"]))
    return len(rows)


METRIC_WORDS = [("cod_share_pct", re.compile(r"\bcod\b.{0,30}\b(share|orders?)\b.{0,20}?(\d+(?:\.\d+)?)\s*%", re.I)),
                ("return_rate_pct", re.compile(r"\breturns?\b.{0,30}?(\d+(?:\.\d+)?)\s*%", re.I))]


def _data_value(w, metric: str, subject: str, today: str):
    t = _tables(w)
    if metric == "daily_budget" and "meta_activity_log" in t:
        rows = w.execute("SELECT event_time, old_value, new_value FROM meta_activity_log WHERE object_id=? AND event_type IN "
                         "('Campaign budget updated','Ad set budget updated','Campaign created','Ad set created') "
                         "AND CAST(event_time AS DATE) <= ? ORDER BY event_time DESC", [subject, today]).fetchall()
        rows = [r for r in rows if _money(r[2])[0] is not None]
        if not rows:
            return None
        last = _chain([r for r in rows if r[0] == rows[0][0]], 1, 2)[-1]
        return _money(last[2])[0]
    if metric in ("cod_share_pct", "return_rate_pct") and "orders_enriched" in t:
        col = "is_cod" if metric == "cod_share_pct" else "returned"
        r = w.execute(f"SELECT AVG(CASE WHEN {col} THEN 1.0 ELSE 0.0 END) * 100 FROM orders_enriched "  # noqa: S608
                      "WHERE order_date > CAST(? AS DATE) - INTERVAL 90 DAY AND order_date <= CAST(? AS DATE)",
                      [today, today]).fetchone()
        return round(float(r[0]), 1) if r and r[0] is not None else None
    return None


def check_contradictions(con, w, today: str, tolerance: float = 0.15) -> int:
    """Flag active number facts the warehouse now disagrees with (more than 15% apart). The owner decides."""
    if w is None:
        return 0
    n = 0
    for r in con.execute("SELECT * FROM facts WHERE status='active' AND valid_to IS NULL").fetchall():
        v = _loads(r["value"], None)
        metric, fv = (_metric(v), v.get("value")) if isinstance(v, dict) else (None, None)
        if not metric:
            for m, rx in METRIC_WORDS:
                hit = rx.search(r["statement"])
                if hit:
                    metric, fv = m, float(hit.groups()[-1])
                    break
        if not metric or not isinstance(fv, (int, float)):
            continue
        try:
            dv = _data_value(w, metric, r["subject"], today)
        except Exception:  # noqa: BLE001
            dv = None
        flags = _loads(r["flags"], {})
        if dv is None:
            continue
        off = abs(dv - fv) / max(abs(fv), 1e-9) > tolerance
        if off:
            flags["contradicted"] = {"metric": metric, "fact": fv, "data": dv, "checked": today}
            n += 1
        elif "contradicted" in flags:
            flags.pop("contradicted")
        else:
            continue
        con.execute("UPDATE facts SET flags=?, updated_at=? WHERE id=?", (json.dumps(flags), _now(), r["id"]))
    return n


GROUPS = {  # pattern id -> (which episodes, horizon, statement template parts)
    "budget_raise_over_20": (lambda e: e["action"] == "budget_up" and (e["change_pct"] or 0) > 20, 3,
                             "budget raises over 20%"),
    "budget_raise_up_to_20": (lambda e: e["action"] == "budget_up" and 0 < (e["change_pct"] or 0) <= 20, 3,
                              "budget raises up to 20%"),
    "budget_cut": (lambda e: e["action"] == "budget_down", 3, "budget cuts"),
    "reactivation": (lambda e: e["action"] == "reactivate", 7, "reactivations of paused campaigns or ad sets"),
}


def promote_patterns(con, today: str) -> list[dict]:
    """A pattern seen 3 or more times across episodes becomes a candidate fact the owner confirms or rejects.
    ROAS 'fell' / 'rose' means the after window was more than 10% below / above the same-length window before. It is
    promoted only when it happened in at least half the cases AND 10 points more often than after any change in the
    account at the same horizon (the base rate), so ordinary drift after a change is not taken for a pattern."""
    eps = con.execute("SELECT id, action, change_pct, outcome FROM episodes WHERE kind='change' AND source='meta_change' "
                      "AND date <= ?", (today,)).fetchall()
    base: dict = {}
    for h in {g[1] for g in GROUPS.values()}:
        ch = [x["roas_change_pct"] for e in eps if (x := _loads(e["outcome"], {}).get(str(h)) or {}).get("status") == "done"
              and x.get("roas_change_pct") is not None]
        base[h] = {"drop": sum(c < -10 for c in ch) / max(1, len(ch)), "rise": sum(c > 10 for c in ch) / max(1, len(ch)),
                   "n": len(ch)}
    made = []
    for pid, (want, h, label) in GROUPS.items():
        cases = []
        for e in eps:
            if not want(e):
                continue
            x = _loads(e["outcome"], {}).get(str(h)) or {}
            if x.get("status") == "done" and x.get("roas_change_pct") is not None:
                cases.append((e["id"], x["roas_change_pct"]))
        n = len(cases)
        down = [c for c in cases if c[1] < -10]
        up = [c for c in cases if c[1] > 10]
        for side, hits, word in (("drop", down, "fell"), ("rise", up, "rose")):
            rate = len(hits) / max(1, n)
            if len(hits) < PATTERN_MIN or rate < 0.5 or rate < base[h][side] + 0.1:
                continue
            med = sorted(c[1] for c in hits)[len(hits) // 2]
            what = "recovered" if pid == "reactivation" and side == "rise" else word
            stmt = (f"In this account, {label} were followed by ROAS that {what} by more than 10% over the next {h} days "
                    f"in {len(hits)} of {n} cases (median {med:+.0f}%), against {base[h][side]:.0%} after any change "
                    f"in the account ({base[h]['n']} changes).")
            key_metric = f"pattern:{pid}:{side}"
            r = remember_fact(None, stmt, source="reflect", subject="account", kind="pattern", con=con,
                              value={"metric": key_metric, "value": [len(hits), n]}, by="reflect",
                              evidence=[f"E{c[0]}" for c in hits[:40]], valid_from=today, confidence=round(len(hits) / n, 2))
            made.append({"pattern": key_metric, "decision": r["decision"], "id": r["id"], "hits": len(hits), "of": n})
    return made


# ------------------------------------------------------------------ markdown mirror
FACTS_HEAD = """# Facts the agent remembers

Mirror of memory/memory.db, rewritten each night. You can edit it: change a line's words to correct a fact, delete a
line to retire it (or reject a candidate), turn `[ ]` into `[x]` to confirm a candidate, or add a new line
`- your fact` under Active (optionally `- your fact | subject <id>`). Your edits win at the next reflect.
Format: `- [F<id>] statement | source, since, subject, kind`.
"""


def _sha(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def write_mirror(con, root: Path, today: str) -> dict:
    m = Path(root) / "memory"
    act = con.execute("SELECT * FROM facts WHERE status='active' AND valid_to IS NULL ORDER BY subject, kind, id").fetchall()
    cand = con.execute("SELECT * FROM facts WHERE status='candidate' ORDER BY id").fetchall()
    meta = lambda r: f" | {r['source']}, {r['valid_from']}, {r['subject']}, {r['kind']}"  # noqa: E731
    L = [FACTS_HEAD, f"Written {today}.", "", "## Active", ""]
    L += [f"- [F{r['id']}] {r['statement']}{meta(r)}" for r in act] or ["(none yet)"]
    L += ["", "## Candidates (waiting for the owner)", ""]
    L += [f"- [ ] [F{r['id']}] {r['statement']}{meta(r)}" for r in cand] or ["(none)"]
    text = "\n".join(L) + "\n"
    (m / "facts.md").write_text(text, encoding="utf-8")
    _kv(con, "facts_md_hash", _sha(text))
    _kv(con, "facts_md_ids", " ".join(f"[F{r['id']}]" for r in [*act, *cand]))
    eps = con.execute("SELECT * FROM episodes ORDER BY date DESC, at DESC, id DESC LIMIT ?", (MIRROR_EPISODES,)).fetchall()
    E = ["# Episodes (most recent 200, read only)", "", "Mirror of memory/memory.db. Outcomes compare the same number of "
         "days before and after the change day.", ""] + [_episode_line(r) for r in eps]
    (m / "episodes.md").write_text("\n".join(E) + "\n", encoding="utf-8")
    return {"facts_md": len(act) + len(cand), "episodes_md": len(eps)}


LINE = re.compile(r"^- (?:\[(?P<box>[ xX])\] )?(?:\[F(?P<id>\d+)\] )?(?P<text>.+?)(?: \| (?P<meta>[^|]*))?$")


def import_mirror(con, root: Path, today: str) -> dict:
    """If the owner edited facts.md since the last mirror, apply the edits first. The owner's edit wins."""
    p = Path(root) / "memory" / "facts.md"
    if not p.exists():
        return {"imported": False}
    text = p.read_text(encoding="utf-8")
    last = _kv(con, "facts_md_hash")
    if last is None or _sha(text) == last:
        return {"imported": False}
    out = {"imported": True, "edited": 0, "added": 0, "confirmed": 0, "retired": 0, "rejected": 0}
    section, seen = None, set()
    for ln in text.splitlines():
        if ln.startswith("## "):
            section = "active" if ln.lower().startswith("## active") else "candidates" if ln.lower().startswith("## cand") else None
            continue
        m = LINE.match(ln.rstrip())
        if not section or not m:
            continue
        stmt = m.group("text").strip()
        if m.group("id"):
            fid = int(m.group("id"))
            seen.add(fid)
            r = con.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
            if r is None or r["status"] not in ("active", "candidate"):
                continue
            if r["status"] == "candidate" and (m.group("box") or " ").lower() == "x":
                confirm(root, fid, "owner", con=con)
                out["confirmed"] += 1
            if normalize(stmt) != r["norm"]:
                edit(root, fid, statement=stmt, by="owner", con=con)
                out["edited"] += 1
        elif section == "active" and stmt and not stmt.startswith("("):
            subj = re.search(r"subject\s+(\S+)", m.group("meta") or "")
            r = remember_fact(root, stmt, source="owner", by="facts.md", subject=subj.group(1) if subj else "account",
                              kind=_guess_kind(stmt), valid_from=today, con=con)
            out["added"] += r["decision"] in ("add", "supersede")
    listed = re.findall(r"\[F(\d+)\]", _kv(con, "facts_md_ids") or "")
    for fid in (int(x) for x in listed):
        if fid in seen:
            continue
        r = con.execute("SELECT status FROM facts WHERE id=?", (fid,)).fetchone()
        if r and r["status"] == "active":
            retire(root, fid, "owner", "deleted from facts.md", con=con)
            out["retired"] += 1
        elif r and r["status"] == "candidate":
            reject(root, fid, "owner", "deleted from facts.md", con=con)
            out["rejected"] += 1
    return out


@trace.meter("memory", "reflect")
def reflect(root: Path, today=None) -> dict:
    """The nightly pass: owner's facts.md edits first, then outcomes now due, duplicates merged, stale candidates
    retired, facts the data contradicts flagged, repeated patterns promoted to candidates, the markdown mirror."""
    root = Path(root)
    td = _day(today)
    con = connect(root)
    w = _warehouse(root)
    try:
        out = {"today": td, "owner_edits": import_mirror(con, root, td)}
        daily = Daily(w)
        out["outcomes_filled"] = fill_outcomes(con, daily)
        out["merged"] = merge_duplicates(con, td)
        out["candidates_retired"] = expire_candidates(con, td)
        out["contradicted"] = check_contradictions(con, w, td)
        out["patterns"] = promote_patterns(con, td)
        out["mirror"] = write_mirror(con, root, td)
        _kv(con, "last_reflect", td)
        con.commit()
        out["counts"] = counts(con)
        return out
    finally:
        con.close()
        if w is not None:
            w.close()


# ------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.memory.agent_memory")
    ap.add_argument("brand")
    ap.add_argument("cmd", choices=["backfill", "reflect", "search", "working", "history", "counts"])
    ap.add_argument("query", nargs="?", default="")
    ap.add_argument("--entities", default="")
    ap.add_argument("--situation", default="")
    ap.add_argument("--today")
    ap.add_argument("--budget", type=int, default=6000)
    a = ap.parse_args(argv)
    root = Path(a.brand).resolve()
    p = lambda x: print(json.dumps(x, indent=2, default=str, ensure_ascii=False))  # noqa: E731
    if a.cmd == "backfill":
        p(backfill(root, a.today))
    elif a.cmd == "reflect":
        p(reflect(root, a.today))
    elif a.cmd == "search":
        for r in search(root, a.query):
            print(f"[{'F' if r['type'] == 'fact' else 'E'}{r['id']}] {r.get('statement') or r.get('what')}")
    elif a.cmd == "history":
        p(history(root, int(a.query)))
    elif a.cmd == "counts":
        con = connect(root)
        p(counts(con))
        con.close()
    else:
        print(working_memory(root, [e for e in a.entities.split(",") if e], a.situation, a.today, a.budget))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
