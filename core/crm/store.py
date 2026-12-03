"""The CRM database: agency/crm/crm.sqlite (stdlib sqlite3; git ignores it; no pack carries it).

Tables: leads, contacts, activities, calls, transcripts, tags, documents, onboarding, settings, and events (every change,
hash-chained, so a later edit by hand shows up). Nothing here stores a key, a token for a client's account or a
password: the onboarding page writes those to clients/<brand>/.env only (core/crm/onboard.py).

    crm = CRM(repo)                       # opens (and makes) agency/crm/crm.sqlite
    lead, merged = crm.add_lead({...}, by="owner", source="calendly")   # matched by email, then by website domain
    crm.update_lead(lead["id"], {"stage": "booked"}, by="owner")
    crm.today()                            # calls today, follow-ups overdue / today / this week, new this week
    crm.leads(q="lumen", quick="overdue")  # search and quick filters
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from core.crm import crm_dir

STAGES = [
    ("new", "New lead"), ("booked", "Call booked"), ("discovery", "Discovery done"), ("audit", "Sample or audit"),
    ("proposal", "Proposal sent"), ("negotiation", "Negotiation"), ("won", "Won"), ("lost", "Lost"), ("nurture", "Nurture"),
]
STAGE_IDS = [s for s, _ in STAGES]
OPEN_STAGES = {"new", "booked", "discovery", "audit", "proposal", "negotiation"}
SOURCES = [
    ("meta_ad", "Meta ad"), ("calendly", "Calendly"), ("google_calendar", "Google Calendar"), ("referral", "Referral"),
    ("warm_intro", "Warm intro"), ("instagram_dm", "Instagram DM"), ("website", "Website"), ("other", "Other"),
]
SOURCE_IDS = [s for s, _ in SOURCES]
SERVICES = [
    ("meta_ads", "Meta ads"), ("google_ads", "Google ads"), ("creative", "Creative"), ("retention", "Email and SMS"),
    ("full_stack", "Full growth"), ("audit", "Audit only"), ("other", "Other"),
]
SERVICE_IDS = [s for s, _ in SERVICES]
QUICK = [
    ("open", "Open"), ("overdue", "Overdue next step"), ("due_week", "Due this week"), ("hot", "Hot"),
    ("high_value", "High value"), ("new_week", "New this week"), ("no_show", "No-show follow-up"), ("nurture", "Nurture"),
]
ACTIVITY_KINDS = ("note", "task", "email", "call", "meeting", "stage", "system", "document", "onboarding")
FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "outlook.com", "hotmail.com", "live.com",
             "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com", "rediffmail.com", "ymail.com", "gmx.com",
             "msn.com", "mail.com", "zoho.com", "yandex.com"}
EMAIL = re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
LEAD_FIELDS = ("brand_name", "contact_name", "email", "phone", "website", "owner", "source", "category", "service", "stage",
               "hot", "deal_value", "currency", "next_action", "next_action_date", "notes", "lost_reason")
# Words that mark a value as secret: such keys never reach the change log.
SECRETISH = re.compile(r"(token|secret|password|passwd|api_?key|private|signature|cookie|session|^ip$|^key$|^value$|^fields$)", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
  id TEXT PRIMARY KEY, brand_name TEXT NOT NULL, contact_name TEXT, email TEXT, phone TEXT, website TEXT, domain TEXT,
  owner TEXT, source TEXT, category TEXT, service TEXT, stage TEXT NOT NULL DEFAULT 'new', hot INTEGER NOT NULL DEFAULT 0,
  deal_value REAL, currency TEXT, next_action TEXT, next_action_date TEXT, notes TEXT, lost_reason TEXT,
  client_brand_id TEXT, external TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  stage_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS leads_email ON leads(email);
CREATE INDEX IF NOT EXISTS leads_domain ON leads(domain);
CREATE TABLE IF NOT EXISTS contacts (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, name TEXT, email TEXT, phone TEXT, role TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activities (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, kind TEXT NOT NULL, text TEXT, due_date TEXT, done INTEGER NOT NULL DEFAULT 0,
  at TEXT NOT NULL, by TEXT);
CREATE INDEX IF NOT EXISTS activities_lead ON activities(lead_id);
CREATE TABLE IF NOT EXISTS calls (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, title TEXT, starts_at TEXT, ends_at TEXT, source TEXT, external_id TEXT,
  status TEXT NOT NULL DEFAULT 'booked', join_url TEXT, notes TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS calls_lead ON calls(lead_id);
CREATE TABLE IF NOT EXISTS transcripts (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, call_id TEXT, source TEXT, title TEXT, text TEXT, words INTEGER,
  external_id TEXT, analysis TEXT, analyzed_by TEXT, analyzed_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tags (
  lead_id TEXT NOT NULL, tag TEXT NOT NULL, source TEXT, at TEXT NOT NULL, PRIMARY KEY (lead_id, tag));
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, kind TEXT NOT NULL, template TEXT, title TEXT, body_md TEXT, fields TEXT,
  doc_hash TEXT, status TEXT NOT NULL DEFAULT 'draft', token TEXT UNIQUE, expires_at TEXT, created_at TEXT NOT NULL,
  sent_at TEXT, viewed_at TEXT, signed_at TEXT, signer_name TEXT, signer_email TEXT, signer_ip_hash TEXT, record TEXT,
  record_hash TEXT);
CREATE TABLE IF NOT EXISTS onboarding (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, brand_id TEXT NOT NULL, brand_name TEXT, token TEXT UNIQUE, expires_at TEXT,
  items TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  client_created_at TEXT);
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS reviews (
  transcript_id TEXT PRIMARY KEY, rubric TEXT, score REAL, criteria TEXT, metrics TEXT, review TEXT, method TEXT, model TEXT,
  at TEXT NOT NULL, by TEXT);
CREATE TABLE IF NOT EXISTS playbook (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT, body TEXT, criterion TEXT, objection TEXT, quote TEXT, source_tid TEXT,
  wins INTEGER, n INTEGER, status TEXT NOT NULL DEFAULT 'suggested', created_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, by TEXT, entity TEXT, entity_id TEXT, action TEXT,
  detail TEXT, prev_hash TEXT, hash TEXT);
"""

DEFAULT_SETTINGS = {"agency_name": "", "agency_email": "", "meta_business_id": "", "public_url": "", "currency": "INR",
                    "high_value_at": 100000, "team": [], "sign_days": 14, "onboard_days": 30,
                    "reps": [], "competitors": [], "demo": False, "recording_consent": False}
# columns added after the first release: (table, column, type). CRM() adds any that are missing.
MIGRATE = [("transcripts", "rep", "TEXT"), ("transcripts", "started_at", "TEXT"), ("transcripts", "duration_s", "REAL"),
           ("transcripts", "segments", "TEXT"), ("transcripts", "demo", "INTEGER NOT NULL DEFAULT 0"), ("transcripts", "attendees", "TEXT"),
           ("leads", "demo", "INTEGER NOT NULL DEFAULT 0"), ("calls", "rep", "TEXT")]

_lock = threading.RLock()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}{secrets.token_hex(5)}"


def new_token() -> str:
    """A link token: 32 random bytes, URL-safe (about 43 characters)."""
    return secrets.token_urlsafe(32)


def norm_email(e) -> str:
    e = str(e or "").strip().lower()
    return e if EMAIL.match(e) else ""


def domain_of(website=None, email=None) -> str:
    """The business domain: from the website, else from a work email (never a free mail address)."""
    w = str(website or "").strip().lower()
    if w:
        w = re.sub(r"^[a-z]+://", "", w).split("/")[0].split("?")[0].split(":")[0]
        w = w[4:] if w.startswith("www.") else w
        if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", w):
            return w
    e = norm_email(email)
    if e:
        d = e.split("@", 1)[1]
        if d not in FREE_MAIL:
            return d
    return ""


def safe_detail(d) -> dict:
    """A change-log detail with every secret-looking key taken out."""
    if not isinstance(d, dict):
        return {}
    out = {}
    for k, v in d.items():
        if SECRETISH.search(str(k)):
            continue
        if isinstance(v, dict):
            v = safe_detail(v)
        elif isinstance(v, str):
            v = v[:300]
        out[k] = v
    return out


class CRM:
    def __init__(self, repo: Path | None = None):
        self.dir = crm_dir(repo)
        self.repo = self.dir.parents[1]
        self.path = self.dir / "crm.sqlite"
        self.files = self.dir / "files"
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.db() as con:
            con.executescript(SCHEMA)
            for table, col, typ in MIGRATE:
                have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
                if col not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")

    # ------------------------------------------------------------------ plumbing
    @contextmanager
    def db(self):
        with _lock:
            con = sqlite3.connect(str(self.path), timeout=15)
            con.row_factory = sqlite3.Row
            try:
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

    def log(self, con, by: str, entity: str, entity_id: str, action: str, detail: dict | None = None) -> None:
        """One change, chained to the one before it (sha256 of the previous hash and this row)."""
        prev = con.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        prev_h = prev["hash"] if prev else ""
        at = now()
        det = json.dumps(safe_detail(detail or {}), ensure_ascii=False, sort_keys=True, default=str)
        h = hashlib.sha256(f"{prev_h}|{at}|{by}|{entity}|{entity_id}|{action}|{det}".encode()).hexdigest()
        con.execute("INSERT INTO events (at, by, entity, entity_id, action, detail, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?)",
                    (at, by, entity, entity_id, action, det, prev_h, h))

    def verify_log(self) -> dict:
        """Recompute the chain. ok False names the first row that does not match."""
        with self.db() as con:
            rows = con.execute("SELECT * FROM events ORDER BY seq").fetchall()
        prev = ""
        for r in rows:
            h = hashlib.sha256(f"{prev}|{r['at']}|{r['by']}|{r['entity']}|{r['entity_id']}|{r['action']}|{r['detail']}".encode()).hexdigest()
            if r["prev_hash"] != prev or r["hash"] != h:
                return {"ok": False, "rows": len(rows), "broken_at": r["seq"]}
            prev = h
        return {"ok": True, "rows": len(rows)}

    def events(self, entity_id: str | None = None, limit: int = 200) -> list[dict]:
        with self.db() as con:
            if entity_id:
                rows = con.execute("SELECT * FROM events WHERE entity_id=? ORDER BY seq DESC LIMIT ?", (entity_id, limit)).fetchall()
            else:
                rows = con.execute("SELECT * FROM events ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]

    # ------------------------------------------------------------------ settings
    def settings(self) -> dict:
        with self.db() as con:
            rows = con.execute("SELECT k, v FROM settings").fetchall()
        out = dict(DEFAULT_SETTINGS)
        for r in rows:
            try:
                out[r["k"]] = json.loads(r["v"])
            except ValueError:
                out[r["k"]] = r["v"]
        return out

    def set_settings(self, patch: dict, by: str) -> dict:
        clean = {}
        for k, v in (patch or {}).items():
            if k not in DEFAULT_SETTINGS:
                raise ValueError(f"unknown setting {k!r}")
            if k == "public_url":
                v = str(v or "").strip().rstrip("/")
                if v and not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:\d{2,5})?(/[A-Za-z0-9._~/-]*)?", v):
                    raise ValueError("the public address looks like https://console.youragency.com")
            elif k in ("high_value_at", "sign_days", "onboard_days"):
                v = float(v) if k == "high_value_at" else int(v)
                if v < 0 or (k != "high_value_at" and not 1 <= v <= 365):
                    raise ValueError(f"{k} is out of range")
            elif k == "team":
                v = [str(x).strip()[:60] for x in (v if isinstance(v, list) else str(v).split(",")) if str(x).strip()][:30]
            elif k == "agency_email":
                v = norm_email(v) if str(v or "").strip() else ""
                if str(patch[k] or "").strip() and not v:
                    raise ValueError("that email does not look right")
            elif k == "meta_business_id":
                v = re.sub(r"\D", "", str(v or ""))[:20]
            elif k == "currency":
                v = str(v or "INR").upper()[:3]
            elif k == "reps":
                v = self._clean_reps(v)
            elif k == "competitors":
                v = [str(x).strip()[:60] for x in (v if isinstance(v, list) else str(v).split(",")) if str(x).strip()][:40]
            elif k in ("demo", "recording_consent"):
                v = bool(v) and v not in ("0", "false", "no")
            else:
                v = str(v or "").strip()[:120]
            clean[k] = v
        with self.db() as con:
            for k, v in clean.items():
                con.execute("INSERT INTO settings (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))
            self.log(con, by, "settings", "crm", "update", clean)
        return self.settings()

    @staticmethod
    def _clean_reps(v) -> list[dict]:
        """Salespeople: [{name, email, manager}]. A rep sees their own calls; a manager (or a console owner or guide) sees all."""
        out, seen = [], set()
        for x in v if isinstance(v, list) else []:
            if isinstance(x, str):
                x = {"name": x}
            if not isinstance(x, dict) or not str(x.get("name") or "").strip():
                continue
            name = str(x["name"]).strip()[:60]
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            em = norm_email(x.get("email"))
            if str(x.get("email") or "").strip() and not em:
                raise ValueError(f"the email for {name} does not look right")
            out.append({"name": name, "email": em, "manager": bool(x.get("manager"))})
        return out[:50]

    def reps(self) -> list[dict]:
        """The sales team: the reps setting, else the plain team names."""
        st = self.settings()
        return st.get("reps") or [{"name": n, "email": "", "manager": False} for n in st.get("team") or []]

    # ------------------------------------------------------------------ leads
    def _row(self, r) -> dict:
        d = dict(r)
        d["hot"] = bool(d.get("hot"))
        d["external"] = json.loads(d.get("external") or "{}")
        return d

    def get(self, lead_id: str) -> dict:
        with self.db() as con:
            r = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
            if not r:
                raise KeyError(f"no lead {lead_id}")
            d = self._row(r)
            d["tags"] = [t["tag"] for t in con.execute("SELECT tag FROM tags WHERE lead_id=? ORDER BY tag", (lead_id,))]
        return d

    def find_match(self, email=None, website=None, con=None) -> str | None:
        """A lead with the same email, else the same business domain. Returns its id."""
        e = norm_email(email)
        d = domain_of(website, email)
        def run(c):
            if e:
                r = c.execute("SELECT id FROM leads WHERE email=? ORDER BY created_at LIMIT 1", (e,)).fetchone()
                if r:
                    return r["id"]
                r = c.execute("SELECT lead_id FROM contacts WHERE email=? LIMIT 1", (e,)).fetchone()
                if r:
                    return r["lead_id"]
            if d:
                r = c.execute("SELECT id FROM leads WHERE domain=? ORDER BY created_at LIMIT 1", (d,)).fetchone()
                if r:
                    return r["id"]
            return None
        if con is not None:
            return run(con)
        with self.db() as c:
            return run(c)

    def _clean(self, data: dict, partial: bool) -> dict:
        out = {}
        for k in LEAD_FIELDS:
            if k not in data:
                continue
            v = data[k]
            if k == "stage":
                v = str(v or "new")
                if v not in STAGE_IDS:
                    raise ValueError(f"stage must be one of {', '.join(STAGE_IDS)}")
            elif k == "source":
                v = str(v or "other")
                v = v if v in SOURCE_IDS else "other"
            elif k == "service":
                v = str(v or "")
                v = v if v in SERVICE_IDS or not v else "other"
            elif k == "hot":
                v = 1 if v in (True, 1, "1", "true", "yes", "on") else 0
            elif k == "deal_value":
                if v in (None, ""):
                    v = None
                else:
                    v = float(str(v).replace(",", "").strip())
                    if v < 0 or v > 1e12:
                        raise ValueError("deal value is out of range")
            elif k == "email":
                raw = str(v or "").strip()
                v = norm_email(raw)
                if raw and not v:
                    raise ValueError("that email does not look right")
            elif k == "next_action_date":
                v = str(v or "")[:10]
                if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                    raise ValueError("next action date is yyyy-mm-dd")
                v = v or None
            elif k == "notes":
                v = str(v or "")[:5000]
            else:
                v = str(v or "").strip()[:200] or None
            out[k] = v
        if not partial and not (out.get("brand_name") or "").strip():
            out["brand_name"] = (data.get("contact_name") or out.get("email") or "New lead").strip()[:200]
        return out

    def add_lead(self, data: dict, by: str = "owner", source: str | None = None, external: dict | None = None) -> tuple[dict, bool]:
        """Add a lead, or merge into the one that has the same email or business domain. (lead, merged)."""
        data = dict(data or {})
        if source and not data.get("source"):
            data["source"] = source
        clean = self._clean(data, partial=False)
        with self.db() as con:
            match = self.find_match(clean.get("email"), clean.get("website"), con)
            if match:
                cur = dict(con.execute("SELECT * FROM leads WHERE id=?", (match,)).fetchone())
                fill = {k: v for k, v in clean.items() if v not in (None, "", 0) and not cur.get(k) and k not in ("stage",)}
                ext = json.loads(cur.get("external") or "{}")
                ext.update(external or {})
                sets = {**fill, "external": json.dumps(ext), "updated_at": now()}
                if fill.get("website") or fill.get("email"):
                    sets["domain"] = domain_of(fill.get("website") or cur.get("website"), fill.get("email") or cur.get("email")) or cur.get("domain")
                con.execute(f"UPDATE leads SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), match))
                e = clean.get("email")
                if e and e != cur.get("email") and not con.execute("SELECT 1 FROM contacts WHERE lead_id=? AND email=?", (match, e)).fetchone():
                    con.execute("INSERT INTO contacts (id, lead_id, name, email, phone, role, created_at) VALUES (?,?,?,?,?,?,?)",
                                (new_id("C"), match, clean.get("contact_name"), e, clean.get("phone"), None, now()))
                self._activity(con, match, "system", f"Matched again from {self._src_label(clean.get('source'))}", by=by)
                self.log(con, by, "lead", match, "merge", {"filled": sorted(fill), "source": clean.get("source")})
                lead_id, merged = match, True
            else:
                lead_id, t = new_id("L"), now()
                row = {"id": lead_id, "stage": "new", "hot": 0, "source": "other", "currency": self.settings().get("currency", "INR"),
                       **clean, "domain": domain_of(clean.get("website"), clean.get("email")), "external": json.dumps(external or {}),
                       "created_at": t, "updated_at": t, "stage_at": t}
                con.execute(f"INSERT INTO leads ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
                self._activity(con, lead_id, "system", f"Lead added from {self._src_label(row['source'])}", by=by)
                self.log(con, by, "lead", lead_id, "add", {"source": row["source"], "stage": row["stage"]})
                merged = False
        return self.get(lead_id), merged

    @staticmethod
    def _src_label(s) -> str:
        return dict(SOURCES).get(s or "other", "Other")

    def update_lead(self, lead_id: str, patch: dict, by: str = "owner") -> dict:
        clean = self._clean(patch or {}, partial=True)
        if not clean:
            return self.get(lead_id)
        with self.db() as con:
            cur = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
            if not cur:
                raise KeyError(f"no lead {lead_id}")
            sets = {**clean, "updated_at": now()}
            if "email" in clean or "website" in clean:
                sets["domain"] = domain_of(clean.get("website", cur["website"]), clean.get("email", cur["email"]))
            if clean.get("stage") and clean["stage"] != cur["stage"]:
                sets["stage_at"] = now()
                self._activity(con, lead_id, "stage", f"{dict(STAGES)[cur['stage']]} to {dict(STAGES)[clean['stage']]}", by=by)
            con.execute(f"UPDATE leads SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), lead_id))
            changed = {k: v for k, v in clean.items() if v != cur[k]}
            self.log(con, by, "lead", lead_id, "update", {k: (v if k not in ("notes",) else "(edited)") for k, v in changed.items()})
        return self.get(lead_id)

    def delete_lead(self, lead_id: str, by: str = "owner") -> dict:
        """Remove a lead and everything under it (for a duplicate or a test). The change log keeps that it happened."""
        with self.db() as con:
            if not con.execute("SELECT 1 FROM leads WHERE id=?", (lead_id,)).fetchone():
                raise KeyError(f"no lead {lead_id}")
            if con.execute("SELECT 1 FROM documents WHERE lead_id=? AND status='signed'", (lead_id,)).fetchone():
                raise ValueError("this lead has a signed document; mark it Lost instead of deleting it")
            con.execute("DELETE FROM reviews WHERE transcript_id IN (SELECT id FROM transcripts WHERE lead_id=?)", (lead_id,))
            for t in ("contacts", "activities", "calls", "transcripts", "tags", "documents", "onboarding"):
                con.execute(f"DELETE FROM {t} WHERE lead_id=?", (lead_id,))
            con.execute("DELETE FROM leads WHERE id=?", (lead_id,))
            self.log(con, by, "lead", lead_id, "delete", {})
        return {"ok": True}

    # ------------------------------------------------------------------ activities and tags
    def _activity(self, con, lead_id: str, kind: str, text: str, due: str | None = None, by: str = "owner") -> str:
        aid = new_id("A")
        con.execute("INSERT INTO activities (id, lead_id, kind, text, due_date, done, at, by) VALUES (?,?,?,?,?,?,?,?)",
                    (aid, lead_id, kind, (text or "")[:4000], due, 0, now(), by))
        return aid

    def add_activity(self, lead_id: str, kind: str, text: str, due: str | None = None, by: str = "owner") -> dict:
        if kind not in ACTIVITY_KINDS:
            raise ValueError(f"kind must be one of {', '.join(ACTIVITY_KINDS)}")
        if not str(text or "").strip():
            raise ValueError("write something first")
        if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(due)):
            raise ValueError("due date is yyyy-mm-dd")
        with self.db() as con:
            if not con.execute("SELECT 1 FROM leads WHERE id=?", (lead_id,)).fetchone():
                raise KeyError(f"no lead {lead_id}")
            aid = self._activity(con, lead_id, kind, str(text).strip(), due or None, by)
            con.execute("UPDATE leads SET updated_at=? WHERE id=?", (now(), lead_id))
            self.log(con, by, "activity", aid, "add", {"lead": lead_id, "kind": kind, "due": due})
        return {"id": aid}

    def done_activity(self, activity_id: str, done: bool = True, by: str = "owner") -> dict:
        with self.db() as con:
            n = con.execute("UPDATE activities SET done=? WHERE id=?", (1 if done else 0, activity_id)).rowcount
            if not n:
                raise KeyError(f"no activity {activity_id}")
            self.log(con, by, "activity", activity_id, "done" if done else "reopen", {})
        return {"ok": True}

    def set_tags(self, lead_id: str, tags: list[str], source: str = "owner", replace: bool = False) -> list[str]:
        clean = sorted({re.sub(r"[^a-z0-9-]+", "-", str(t).lower()).strip("-")[:40] for t in tags or [] if str(t).strip()} - {""})
        with self.db() as con:
            if replace:
                con.execute("DELETE FROM tags WHERE lead_id=? AND source=?", (lead_id, source))
            for t in clean:
                con.execute("INSERT OR IGNORE INTO tags (lead_id, tag, source, at) VALUES (?,?,?,?)", (lead_id, t, source, now()))
            self.log(con, source, "lead", lead_id, "tags", {"tags": clean})
        return self.get(lead_id)["tags"]

    def remove_tag(self, lead_id: str, tag: str, by: str = "owner") -> list[str]:
        with self.db() as con:
            con.execute("DELETE FROM tags WHERE lead_id=? AND tag=?", (lead_id, tag))
            self.log(con, by, "lead", lead_id, "untag", {"tag": tag})
        return self.get(lead_id)["tags"]

    # ------------------------------------------------------------------ calls
    def add_call(self, lead_id: str, starts_at: str | None, ends_at: str | None = None, title: str = "", source: str = "manual",
                 external_id: str | None = None, status: str = "booked", join_url: str | None = None, by: str = "owner") -> dict:
        if status not in ("booked", "done", "no_show", "canceled"):
            raise ValueError("status is booked, done, no_show or canceled")
        with self.db() as con:
            if external_id:
                r = con.execute("SELECT id FROM calls WHERE external_id=?", (external_id,)).fetchone()
                if r:
                    con.execute("UPDATE calls SET starts_at=coalesce(?, starts_at), ends_at=coalesce(?, ends_at), title=coalesce(?, title), "
                                "status=? WHERE id=?", (starts_at, ends_at, title or None, status, r["id"]))
                    self.log(con, by, "call", r["id"], "update", {"status": status, "source": source})
                    return {"id": r["id"], "new": False}
            cid = new_id("K")
            con.execute("INSERT INTO calls (id, lead_id, title, starts_at, ends_at, source, external_id, status, join_url, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)", (cid, lead_id, title or "Call", starts_at, ends_at, source, external_id, status,
                                                         join_url if join_url and str(join_url).startswith("https://") else None, now()))
            when = (starts_at or "")[:16].replace("T", " ")
            self._activity(con, lead_id, "call", f"Call {status.replace('_', ' ')}: {title or 'Call'} {when}".strip(), by=by)
            self.log(con, by, "call", cid, "add", {"lead": lead_id, "status": status, "source": source})
            lead = con.execute("SELECT stage FROM leads WHERE id=?", (lead_id,)).fetchone()
            if lead and lead["stage"] == "new" and status == "booked":
                con.execute("UPDATE leads SET stage='booked', stage_at=?, updated_at=? WHERE id=?", (now(), now(), lead_id))
                self._activity(con, lead_id, "stage", "New lead to Call booked", by=by)
        return {"id": cid, "new": True}

    def set_call(self, call_id: str, patch: dict, by: str = "owner") -> dict:
        allowed = {k: patch[k] for k in ("status", "notes", "title", "starts_at") if k in (patch or {})}
        if "status" in allowed and allowed["status"] not in ("booked", "done", "no_show", "canceled"):
            raise ValueError("status is booked, done, no_show or canceled")
        if not allowed:
            raise ValueError("nothing to change")
        with self.db() as con:
            r = con.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
            if not r:
                raise KeyError(f"no call {call_id}")
            con.execute(f"UPDATE calls SET {', '.join(k + '=?' for k in allowed)} WHERE id=?", (*allowed.values(), call_id))
            if allowed.get("status") and allowed["status"] != r["status"]:
                self._activity(con, r["lead_id"], "call", f"Call marked {allowed['status'].replace('_', ' ')}", by=by)
                if allowed["status"] == "done":
                    lead = con.execute("SELECT stage FROM leads WHERE id=?", (r["lead_id"],)).fetchone()
                    if lead and lead["stage"] in ("new", "booked"):
                        con.execute("UPDATE leads SET stage='discovery', stage_at=?, updated_at=? WHERE id=?", (now(), now(), r["lead_id"]))
                        self._activity(con, r["lead_id"], "stage", f"{dict(STAGES)[lead['stage']]} to Discovery done", by=by)
            self.log(con, by, "call", call_id, "update", {k: v for k, v in allowed.items() if k != "notes"})
        return {"ok": True}

    def calls(self, lead_id: str | None = None) -> list[dict]:
        with self.db() as con:
            q = ("SELECT c.*, l.brand_name, l.contact_name, l.owner FROM calls c JOIN leads l ON l.id=c.lead_id"
                 + (" WHERE c.lead_id=?" if lead_id else "") + " ORDER BY c.starts_at DESC")
            rows = con.execute(q, (lead_id,) if lead_id else ()).fetchall()
            has_tx = {r["call_id"] for r in con.execute("SELECT call_id FROM transcripts WHERE call_id IS NOT NULL")}
        return [{**dict(r), "has_transcript": r["id"] in has_tx} for r in rows]

    # ------------------------------------------------------------------ transcripts
    def add_transcript(self, lead_id: str, text: str, source: str = "text", title: str = "", call_id: str | None = None,
                       external_id: str | None = None, by: str = "owner", rep: str | None = None, started_at: str | None = None,
                       duration_s: float | None = None, segments: list | None = None, attendees: list | None = None,
                       demo: bool = False) -> dict:
        text = str(text or "").strip()
        if len(text) < 20:
            raise ValueError("the transcript is empty or too short")
        if len(text) > 2_000_000:
            raise ValueError("the transcript is too long (2 MB at most)")
        with self.db() as con:
            if not con.execute("SELECT 1 FROM leads WHERE id=?", (lead_id,)).fetchone():
                raise KeyError(f"no lead {lead_id}")
            if external_id:
                r = con.execute("SELECT id FROM transcripts WHERE external_id=?", (external_id,)).fetchone()
                if r:
                    return {"id": r["id"], "new": False}
            tid = new_id("T")
            con.execute("INSERT INTO transcripts (id, lead_id, call_id, source, title, text, words, external_id, created_at, rep, started_at, "
                        "duration_s, segments, attendees, demo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (tid, lead_id, call_id, source, title or "Call transcript", text, len(text.split()), external_id, now(),
                         (str(rep).strip()[:60] or None) if rep else None, started_at, duration_s,
                         json.dumps(segments, ensure_ascii=False) if segments else None,
                         json.dumps([str(a)[:120] for a in attendees][:30]) if attendees else None, int(bool(demo))))
            self._activity(con, lead_id, "call", f"Transcript added ({source}): {title or 'Call transcript'}", by=by)
            self.log(con, by, "transcript", tid, "add", {"lead": lead_id, "source": source, "words": len(text.split())})
        return {"id": tid, "new": True}

    def transcript(self, tid: str) -> dict:
        with self.db() as con:
            r = con.execute("SELECT t.*, l.brand_name FROM transcripts t JOIN leads l ON l.id=t.lead_id WHERE t.id=?", (tid,)).fetchone()
        if not r:
            raise KeyError(f"no transcript {tid}")
        d = dict(r)
        d["analysis"] = json.loads(d["analysis"]) if d.get("analysis") else None
        d["segments"] = json.loads(d["segments"]) if d.get("segments") else None
        d["attendees"] = json.loads(d["attendees"]) if d.get("attendees") else []
        return d

    def transcripts(self, lead_id: str | None = None) -> list[dict]:
        with self.db() as con:
            q = ("SELECT t.id, t.lead_id, t.call_id, t.source, t.title, t.words, t.analysis, t.analyzed_by, t.analyzed_at, t.created_at, "
                 "t.rep, t.started_at, t.duration_s, t.demo, l.brand_name, l.stage AS lead_stage, l.owner AS lead_owner, "
                 "r.score AS review_score, r.rubric AS review_rubric, r.method AS review_method FROM transcripts t JOIN leads l ON l.id=t.lead_id "
                 "LEFT JOIN reviews r ON r.transcript_id=t.id" + (" WHERE t.lead_id=?" if lead_id else "")
                 + " ORDER BY coalesce(t.started_at, t.created_at) DESC")
            rows = con.execute(q, (lead_id,) if lead_id else ()).fetchall()
        return [{**dict(r), "analysis": json.loads(r["analysis"]) if r["analysis"] else None} for r in rows]

    def save_analysis(self, tid: str, analysis: dict, by_model: str, by: str = "owner") -> dict:
        t = self.transcript(tid)
        with self.db() as con:
            con.execute("UPDATE transcripts SET analysis=?, analyzed_by=?, analyzed_at=? WHERE id=?",
                        (json.dumps(analysis, ensure_ascii=False), by_model, now(), tid))
            con.execute("DELETE FROM tags WHERE lead_id=? AND source='call'", (t["lead_id"],))
            for tag in analysis.get("tags") or []:
                con.execute("INSERT OR IGNORE INTO tags (lead_id, tag, source, at) VALUES (?,?,?,?)", (t["lead_id"], tag, "call", now()))
            self._activity(con, t["lead_id"], "call", f"Call analysed: fit {analysis.get('fit_score')}/100. Next: {analysis.get('next_step') or 'none said'}", by=by)
            self.log(con, by, "transcript", tid, "analyse", {"model": by_model, "fit": analysis.get("fit_score"), "tags": analysis.get("tags")})
        return self.transcript(tid)

    # ------------------------------------------------------------------ lists, search and the day
    def leads(self, q: str = "", stage: str | None = None, quick: str | None = None, owner: str | None = None,
              today: date | None = None) -> list[dict]:
        today = today or date.today()
        with self.db() as con:
            rows = [self._row(r) for r in con.execute("SELECT * FROM leads ORDER BY updated_at DESC")]
            tags: dict[str, list[str]] = {}
            for t in con.execute("SELECT lead_id, tag FROM tags ORDER BY tag"):
                tags.setdefault(t["lead_id"], []).append(t["tag"])
            no_show = {r["lead_id"] for r in con.execute(
                "SELECT lead_id FROM calls c WHERE status='no_show' AND NOT EXISTS (SELECT 1 FROM calls d WHERE d.lead_id=c.lead_id "
                "AND d.status IN ('booked','done') AND coalesce(d.starts_at,'') > coalesce(c.starts_at,''))")}
            next_call = {}
            for r in con.execute("SELECT lead_id, min(starts_at) s FROM calls WHERE status='booked' AND starts_at >= ? GROUP BY lead_id",
                                 (today.isoformat(),)):
                next_call[r["lead_id"]] = r["s"]
        hv = float(self.settings().get("high_value_at") or 0)
        t, week = today.isoformat(), (today + timedelta(days=7)).isoformat()
        wk_ago = (today - timedelta(days=7)).isoformat()
        out = []
        for d in rows:
            d["tags"] = tags.get(d["id"], [])
            d["no_show"] = d["id"] in no_show
            d["next_call"] = next_call.get(d["id"])
            d["open"] = d["stage"] in OPEN_STAGES
            nad = d.get("next_action_date")
            d["overdue"] = bool(d["open"] or d["stage"] == "nurture") and bool(nad) and nad < t
            if stage and d["stage"] != stage:
                continue
            if owner and (d.get("owner") or "") != owner:
                continue
            if quick:
                ok = {"open": d["open"], "overdue": d["overdue"], "nurture": d["stage"] == "nurture", "hot": d["hot"] and d["open"],
                      "due_week": bool(nad) and t <= nad <= week and (d["open"] or d["stage"] == "nurture"),
                      "high_value": d["open"] and (d.get("deal_value") or 0) >= hv > 0,
                      "new_week": d["created_at"][:10] >= wk_ago, "no_show": d["no_show"] and d["stage"] not in ("won", "lost")}.get(quick)
                if ok is None:
                    raise ValueError(f"quick filter is one of {', '.join(k for k, _ in QUICK)}")
                if not ok:
                    continue
            if q:
                hay = " ".join(str(d.get(k) or "") for k in ("brand_name", "contact_name", "email", "phone", "domain", "website",
                                                              "notes", "owner", "category", "next_action")) + " " + " ".join(d["tags"])
                if not all(w in hay.lower() for w in q.lower().split()):
                    continue
            out.append(d)
        return out

    def today(self, today: date | None = None) -> dict:
        today = today or date.today()
        t = today.isoformat()
        week_end = (today + timedelta(days=6 - today.weekday())).isoformat()   # to Sunday
        leads = self.leads(today=today)
        by_id = {d["id"]: d for d in leads}
        with self.db() as con:
            calls = [dict(r) for r in con.execute(
                "SELECT c.*, l.brand_name, l.contact_name, l.owner FROM calls c JOIN leads l ON l.id=c.lead_id "
                "WHERE substr(c.starts_at,1,10)=? ORDER BY c.starts_at", (t,))]
            tasks = [dict(r) for r in con.execute(
                "SELECT a.*, l.brand_name FROM activities a JOIN leads l ON l.id=a.lead_id WHERE a.kind='task' AND a.done=0 "
                "AND a.due_date IS NOT NULL ORDER BY a.due_date")]
            onboarding = [dict(r) for r in con.execute("SELECT id, lead_id, brand_id, brand_name, status, items, updated_at FROM onboarding "
                                                        "WHERE status IN ('open','ready') ORDER BY updated_at DESC")]
        fu = []
        for d in leads:
            if d.get("next_action_date") and (d["open"] or d["stage"] == "nurture"):
                fu.append({"kind": "lead", "lead_id": d["id"], "brand_name": d["brand_name"], "text": d.get("next_action") or "Next step",
                           "due": d["next_action_date"], "owner": d.get("owner"), "hot": d["hot"], "stage": d["stage"]})
        for a in tasks:
            lead = by_id.get(a["lead_id"]) or {}
            fu.append({"kind": "task", "id": a["id"], "lead_id": a["lead_id"], "brand_name": a["brand_name"], "text": a["text"],
                       "due": a["due_date"], "owner": lead.get("owner"), "hot": lead.get("hot"), "stage": lead.get("stage")})
        fu.sort(key=lambda x: (x["due"], not x.get("hot")))
        overdue = [x for x in fu if x["due"] < t]
        due_today = [x for x in fu if x["due"] == t]
        this_week = [x for x in fu if t < x["due"] <= week_end]
        open_leads = [d for d in leads if d["open"]]
        month = t[:7]
        won_month = [d for d in leads if d["stage"] == "won" and (d.get("stage_at") or "")[:7] == month]
        wk_ago = (today - timedelta(days=7)).isoformat()
        return {
            "date": t, "calls": calls, "overdue": overdue, "today": due_today, "week": this_week,
            "no_shows": [d for d in leads if d["no_show"] and d["stage"] not in ("won", "lost")],
            "new_week": [d for d in leads if d["created_at"][:10] >= wk_ago],
            "onboarding": [{**o, "items": json.loads(o["items"] or "{}")} for o in onboarding],
            "numbers": {"open": len(open_leads), "pipeline_value": sum(d.get("deal_value") or 0 for d in open_leads),
                        "hot": sum(1 for d in open_leads if d["hot"]), "won_month": len(won_month),
                        "won_month_value": sum(d.get("deal_value") or 0 for d in won_month),
                        "calls_today": len(calls), "overdue": len(overdue), "due_today": len(due_today), "due_week": len(this_week)},
            "by_stage": [{"stage": s, "label": lbl, "n": sum(1 for d in leads if d["stage"] == s),
                          "value": sum(d.get("deal_value") or 0 for d in leads if d["stage"] == s)} for s, lbl in STAGES],
        }

    def detail(self, lead_id: str) -> dict:
        lead = self.get(lead_id)
        with self.db() as con:
            contacts = [dict(r) for r in con.execute("SELECT * FROM contacts WHERE lead_id=? ORDER BY created_at", (lead_id,))]
            acts = [dict(r) for r in con.execute("SELECT * FROM activities WHERE lead_id=? ORDER BY at DESC", (lead_id,))]
            docs = [dict(r) for r in con.execute(
                "SELECT id, kind, template, title, status, doc_hash, expires_at, created_at, sent_at, viewed_at, signed_at, signer_name "
                "FROM documents WHERE lead_id=? ORDER BY created_at DESC", (lead_id,))]
            onb = [dict(r) for r in con.execute("SELECT id, brand_id, brand_name, status, items, expires_at, created_at, client_created_at "
                                                 "FROM onboarding WHERE lead_id=? ORDER BY created_at DESC", (lead_id,))]
        for o in onb:
            o["items"] = json.loads(o["items"] or "{}")
        return {"lead": lead, "contacts": contacts, "activities": acts, "calls": self.calls(lead_id),
                "transcripts": self.transcripts(lead_id), "documents": docs, "onboarding": onb}
