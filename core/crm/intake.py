"""Leads in: Calendly, Google Calendar, Meta lead forms, a CSV, or by hand. Read-only everywhere.

Every source becomes the same lead shape and goes through CRM.add_lead, which matches by email first, then by the
business's website domain (a free mail address like gmail.com never counts as a domain).

    import_csv(crm, text)                           any spreadsheet export (column names are matched loosely)
    apply_calendly(crm, payload)                    a Calendly webhook (invitee.created | invitee.canceled | invitee_no_show.created)
    import_calendly_csv(crm, text)                  Calendly's "Export" of scheduled events
    import_ics(crm, text)                           a Google Calendar .ics file or its private feed (fetch_ics, read-only GET)
    import_meta_csv(crm, text)                      Meta lead form export (CSV, often UTF-16 and tab separated)
    apply_meta_webhook(crm, payload, fetch=None)    Meta's leadgen webhook; the lead's answers need one read-only fetch
    calendly_signature_ok / meta_signature_ok       webhook signatures (keys in agency/.env)

Nothing here sends anything to anyone.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import re
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

from core.crm.store import CRM, FREE_MAIL, SOURCES, STAGES, norm_email

ALIASES = {
    "brand_name": ["brand", "brand name", "company", "company name", "company_name", "business", "business name", "store",
                   "store name", "organisation", "organization", "account", "lead name", "deal", "deal name"],
    "contact_name": ["name", "full name", "full_name", "contact", "contact name", "person", "invitee name", "founder"],
    "first_name": ["first name", "first_name", "invitee first name", "given name"],
    "last_name": ["last name", "last_name", "invitee last name", "surname", "family name"],
    "email": ["email", "e-mail", "email address", "work email", "invitee email", "contact email", "work_email"],
    "phone": ["phone", "phone number", "phone_number", "mobile", "whatsapp", "contact number", "text reminder number"],
    "website": ["website", "site", "url", "store url", "website url", "domain", "web", "store link"],
    "source": ["source", "lead source", "channel"],
    "stage": ["stage", "status", "pipeline stage", "deal stage"],
    "owner": ["owner", "assigned to", "lead owner", "sales rep", "team member"],
    "category": ["category", "industry", "niche", "vertical"],
    "service": ["service", "service type", "services", "interested in"],
    "deal_value": ["value", "deal value", "monthly value", "monthly deal value", "mrr", "retainer", "fee", "amount"],
    "next_action": ["next action", "next step", "follow up", "follow-up"],
    "next_action_date": ["next action date", "next step date", "follow up date", "follow-up date", "due", "due date"],
    "notes": ["notes", "note", "comments", "description"],
    "hot": ["hot", "priority", "is hot"],
}
STAGE_WORDS = {lbl.lower(): sid for sid, lbl in STAGES} | {sid: sid for sid, _ in STAGES} | {
    "new": "new", "lead": "new", "booked": "booked", "call scheduled": "booked", "discovery": "discovery",
    "sample": "audit", "audit": "audit", "sample/audit": "audit", "proposal": "proposal", "negotiating": "negotiation",
    "closed won": "won", "closed lost": "lost", "nurturing": "nurture"}
SOURCE_WORDS = {lbl.lower(): sid for sid, lbl in SOURCES} | {sid: sid for sid, _ in SOURCES} | {
    "meta": "meta_ad", "facebook": "meta_ad", "facebook ad": "meta_ad", "instagram": "instagram_dm", "ig dm": "instagram_dm",
    "warm": "warm_intro", "intro": "warm_intro", "calendar": "google_calendar", "google calendar": "google_calendar", "site": "website"}
SERVICE_WORDS = {"meta": "meta_ads", "meta ads": "meta_ads", "facebook ads": "meta_ads", "google": "google_ads", "google ads": "google_ads",
                 "creative": "creative", "creatives": "creative", "email": "retention", "retention": "retention", "sms": "retention",
                 "full": "full_stack", "full stack": "full_stack", "performance marketing": "full_stack", "audit": "audit"}


# ------------------------------------------------------------------ text and CSV
def read_text(data) -> str:
    """Bytes or text to text: UTF-8 (with or without a BOM) or UTF-16 (Meta's lead export)."""
    if isinstance(data, str):
        return data.lstrip("﻿")
    b = bytes(data or b"")
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16")
    if len(b) > 3 and b[1:2] == b"\x00" and b[3:4] == b"\x00":
        return b.decode("utf-16-le")
    return b.decode("utf-8-sig", errors="replace")


def csv_rows(text: str) -> list[dict]:
    text = read_text(text)
    if not text.strip():
        return []
    head = text.splitlines()[0]
    delim = max((",", "\t", ";"), key=head.count)
    r = csv.DictReader(io.StringIO(text), delimiter=delim)
    out = []
    for row in r:
        out.append({re.sub(r"\s+", " ", str(k or "")).strip().lower(): (v or "").strip() if isinstance(v, str) else "" for k, v in row.items() if k})
    return out


def _pick(row: dict, field: str) -> str:
    for a in [field, *ALIASES.get(field, [])]:
        if row.get(a):
            return row[a]
    return ""


def _lead_from_row(row: dict, default_source: str = "other") -> dict:
    d = {f: _pick(row, f) for f in ALIASES}
    if not d["contact_name"] and (d["first_name"] or d["last_name"]):
        d["contact_name"] = f"{d['first_name']} {d['last_name']}".strip()
    d.pop("first_name"), d.pop("last_name")
    d["stage"] = STAGE_WORDS.get(d["stage"].lower(), "new") if d["stage"] else "new"
    d["source"] = SOURCE_WORDS.get(d["source"].lower(), "other") if d["source"] else default_source
    d["service"] = SERVICE_WORDS.get(d["service"].lower(), "other") if d["service"] else ""
    d["hot"] = d["hot"].lower() in ("yes", "y", "true", "1", "hot", "high")
    v = re.sub(r"[^\d.]", "", d["deal_value"] or "")
    d["deal_value"] = float(v) if v and v.count(".") <= 1 else None
    nad = d["next_action_date"]
    d["next_action_date"] = _date_only(nad) if nad else None
    if not d["brand_name"]:
        dom = (d["website"] or "").lower()
        d["brand_name"] = re.sub(r"^(https?://)?(www\.)?", "", dom).split(".")[0].replace("-", " ").title() if dom else (d["contact_name"] or "")
    return {k: v for k, v in d.items() if v not in ("", None) or k in ("hot",)}


def _date_only(s: str) -> str | None:
    s = str(s or "").strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    for cand in dict.fromkeys((s, s.split(" ")[0], s.split("T")[0])):
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(cand, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def _tally(res: dict, lead_merged) -> None:
    res["merged" if lead_merged else "added"] += 1


def import_csv(crm: CRM, text, by: str = "owner", source: str = "other") -> dict:
    """Any lead list (a CRM export, a sheet). Rows with neither a name, an email nor a website are skipped."""
    res = {"added": 0, "merged": 0, "skipped": 0, "errors": [], "ids": []}
    for i, row in enumerate(csv_rows(text), start=2):
        d = _lead_from_row(row, source)
        if not (d.get("brand_name") or d.get("email") or d.get("website")):
            res["skipped"] += 1
            continue
        try:
            lead, merged = crm.add_lead(d, by=by)
        except ValueError as e:
            res["errors"].append(f"row {i}: {e}")
            continue
        _tally(res, merged)
        res["ids"].append(lead["id"])
    res["errors"] = res["errors"][:20]
    return res


# ------------------------------------------------------------------ Calendly
def _answers(qas) -> dict:
    out, notes = {}, []
    for qa in qas or []:
        q, a = str((qa or {}).get("question") or ""), str((qa or {}).get("answer") or "").strip()
        if not a:
            continue
        ql = q.lower()
        if re.search(r"brand|company|business|store name", ql) and "brand_name" not in out:
            out["brand_name"] = a
        elif re.search(r"website|store|url|site|link", ql) and "website" not in out:
            out["website"] = a
        elif re.search(r"phone|whatsapp|mobile", ql) and "phone" not in out:
            out["phone"] = a
        notes.append(f"{q.strip()}: {a}")
    if notes:
        out["notes"] = "\n".join(notes)[:3000]
    return out


def parse_calendly(payload: dict) -> dict:
    """{event, status, lead, call} from one Calendly webhook body (API v2)."""
    if not isinstance(payload, dict):
        raise ValueError("send the webhook body as JSON")
    ev = str(payload.get("event") or "")
    p = payload.get("payload") or {}
    if ev == "invitee_no_show.created":
        inv = p.get("invitee") if isinstance(p.get("invitee"), str) else (p.get("invitee") or {}).get("uri")
        return {"event": ev, "status": "no_show", "lead": None, "call": {"external_id": inv}}
    if ev not in ("invitee.created", "invitee.canceled"):
        raise ValueError(f"not a Calendly invitee event: {ev or 'none'}")
    se = p.get("scheduled_event") or {}
    loc = se.get("location") or {}
    lead = {"contact_name": p.get("name") or f"{p.get('first_name') or ''} {p.get('last_name') or ''}".strip(),
            "email": p.get("email"), **_answers(p.get("questions_and_answers")), "source": "calendly"}
    utm = (p.get("tracking") or {}).get("utm_source") or ""
    if str(utm).lower() in ("facebook", "instagram", "fb", "ig", "meta"):
        lead["notes"] = (lead.get("notes", "") + f"\nCame from a {utm} link (utm_source).").strip()
    call = {"external_id": p.get("uri") or se.get("uri"), "starts_at": _iso_local(se.get("start_time")),
            "ends_at": _iso_local(se.get("end_time")), "title": se.get("name") or "Calendly call",
            "join_url": loc.get("join_url") if isinstance(loc, dict) else None}
    return {"event": ev, "status": "canceled" if ev == "invitee.canceled" else "booked", "lead": lead, "call": call}


def apply_calendly(crm: CRM, payload: dict, by: str = "calendly") -> dict:
    x = parse_calendly(payload)
    if x["lead"] is None:   # a no-show: find the call by the invitee address
        ext = x["call"].get("external_id")
        with crm.db() as con:
            r = con.execute("SELECT id FROM calls WHERE external_id=?", (ext,)).fetchone()
        if not r:
            return {"ok": False, "why": "no call with that invitee yet"}
        crm.set_call(r["id"], {"status": "no_show"}, by=by)
        return {"ok": True, "call": r["id"], "status": "no_show"}
    lead, merged = crm.add_lead(x["lead"], by=by, external={"calendly": x["call"].get("external_id")})
    c = crm.add_call(lead["id"], x["call"]["starts_at"], x["call"]["ends_at"], x["call"]["title"], "calendly",
                     x["call"]["external_id"], x["status"], x["call"].get("join_url"), by=by)
    return {"ok": True, "lead": lead["id"], "merged": merged, "call": c["id"], "status": x["status"]}


def import_calendly_csv(crm: CRM, text, by: str = "owner") -> dict:
    res = {"added": 0, "merged": 0, "skipped": 0, "calls": 0, "errors": [], "ids": []}
    for i, row in enumerate(csv_rows(text), start=2):
        qas = [{"question": row.get(f"question {n}", ""), "answer": row.get(f"response {n}", "")} for n in range(1, 11)]
        d = {**_lead_from_row(row, "calendly"), **{k: v for k, v in _answers(qas).items() if v}}
        d["source"] = "calendly"
        if not (d.get("email") or d.get("brand_name")):
            res["skipped"] += 1
            continue
        try:
            lead, merged = crm.add_lead(d, by=by)
        except ValueError as e:
            res["errors"].append(f"row {i}: {e}")
            continue
        _tally(res, merged)
        res["ids"].append(lead["id"])
        start = row.get("start date & time") or row.get("start time") or row.get("event start time") or ""
        if start:
            canceled = (row.get("canceled") or "").lower() in ("true", "yes", "1")
            no_show = (row.get("no show") or row.get("marked as no-show") or "").lower() in ("true", "yes", "1")
            ext = "calendly-csv:" + hashlib.sha1(f"{d.get('email')}|{start}".encode()).hexdigest()[:16]
            crm.add_call(lead["id"], _iso_any(start), _iso_any(row.get("end date & time") or ""), row.get("event type name") or "Calendly call",
                         "calendly", ext, "canceled" if canceled else "no_show" if no_show else "booked", by=by)
            res["calls"] += 1
    res["errors"] = res["errors"][:20]
    return res


def _iso_local(s) -> str | None:
    """An ISO time from an API (UTC 'Z' or with an offset) as this computer's local time, yyyy-mm-ddThh:mm."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.isoformat(timespec="minutes")


def _iso_any(s) -> str | None:
    s = str(s or "").strip()
    if not s:
        return None
    iso = _iso_local(s)
    if iso:
        return iso
    for fmt in ("%Y-%m-%d %I:%M %p", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%m/%d/%Y %I:%M %p", "%Y-%m-%d %I:%M%p"):
        try:
            return datetime.strptime(s, fmt).isoformat(timespec="minutes")
        except ValueError:
            continue
    d = _date_only(s)
    return f"{d}T00:00" if d else None


# ------------------------------------------------------------------ Google Calendar (ICS)
def _unfold(text: str) -> list[str]:
    out: list[str] = []
    for line in read_text(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def _ics_time(value: str, params: str) -> str | None:
    v = value.strip()
    try:
        if re.fullmatch(r"\d{8}", v):
            return datetime.strptime(v, "%Y%m%d").isoformat(timespec="minutes")
        if v.endswith("Z"):
            dt = datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return dt.astimezone().replace(tzinfo=None).isoformat(timespec="minutes")
        return datetime.strptime(v[:15], "%Y%m%dT%H%M%S").isoformat(timespec="minutes")   # floating or TZID: taken as local
    except ValueError:
        return None


def _ics_unescape(s: str) -> str:
    return s.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def parse_ics(text: str) -> list[dict]:
    events, cur = [], None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {"attendees": []}
            continue
        if line == "END:VEVENT":
            if cur is not None:
                events.append(cur)
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        head, value = line.split(":", 1)
        name, _, params = head.partition(";")
        name = name.upper()
        if name == "UID":
            cur["uid"] = value.strip()
        elif name == "SUMMARY":
            cur["summary"] = _ics_unescape(value)[:200]
        elif name == "DESCRIPTION":
            cur["description"] = _ics_unescape(value)[:3000]
        elif name == "DTSTART":
            cur["start"] = _ics_time(value, params)
        elif name == "DTEND":
            cur["end"] = _ics_time(value, params)
        elif name == "STATUS":
            cur["status"] = value.strip().upper()
        elif name == "RECURRENCE-ID":
            cur["recurrence"] = value.strip()
        elif name in ("ATTENDEE", "ORGANIZER"):
            email = norm_email(re.sub(r"^mailto:", "", value.strip(), flags=re.I))
            cn = re.search(r'CN="?([^";:]+)"?', params)
            who = {"email": email, "name": cn.group(1).strip() if cn else "", "organizer": name == "ORGANIZER"}
            if name == "ORGANIZER":
                cur["organizer"] = who
            elif email:
                cur["attendees"].append(who)
        elif name == "LOCATION":
            cur["location"] = _ics_unescape(value)[:300]
    return events


def import_ics(crm: CRM, text, by: str = "owner", own_domains: list[str] | None = None, match: str = "",
               today: date | None = None, past_days: int = 30, future_days: int = 90) -> dict:
    """Calendar events with at least one guest from outside the agency become a lead and a call. Read-only."""
    today = today or date.today()
    lo, hi = (today - timedelta(days=past_days)).isoformat(), (today + timedelta(days=future_days)).isoformat()
    res = {"events": 0, "added": 0, "merged": 0, "calls": 0, "skipped": 0, "ids": []}
    evs = parse_ics(text)
    own = {d.lower() for d in own_domains or []}
    for e in evs:   # the organiser's work domain is the agency's own (a free mail organiser only excludes itself)
        org = (e.get("organizer") or {}).get("email") or ""
        if "@" in org and org.split("@", 1)[1] not in FREE_MAIL:
            own.add(org.split("@", 1)[1])
    for e in evs:
        res["events"] += 1
        start = e.get("start") or ""
        if not start or not (lo <= start[:10] <= hi) or (match and match.lower() not in (e.get("summary") or "").lower()):
            res["skipped"] += 1
            continue
        orgmail = (e.get("organizer") or {}).get("email")
        guests = [a for a in e["attendees"] if a["email"] and a["email"] != orgmail and a["email"].split("@", 1)[1] not in own]
        if not guests:
            res["skipped"] += 1
            continue
        g = guests[0]
        summary = e.get("summary") or "Meeting"
        lead, merged = crm.add_lead({"contact_name": g["name"], "email": g["email"], "source": "google_calendar",
                                     "notes": (e.get("description") or "")[:1500] or None}, by=by)
        _tally(res, merged)
        res["ids"].append(lead["id"])
        ext = "ics:" + (e.get("uid") or hashlib.sha1(f"{summary}|{start}".encode()).hexdigest()[:16]) + (f"|{e['recurrence']}" if e.get("recurrence") else "")
        crm.add_call(lead["id"], start, e.get("end"), summary, "google_calendar", ext,
                     "canceled" if e.get("status") == "CANCELLED" else "booked", by=by)
        res["calls"] += 1
    return res


def fetch_ics(url: str, opener=None, max_bytes: int = 5_000_000) -> str:
    """One read-only GET of a calendar feed (Google: Settings > the calendar > 'Secret address in iCal format')."""
    if not re.match(r"^https://", str(url or "")):
        raise ValueError("the calendar address must start with https://")
    req = urllib.request.Request(url, headers={"User-Agent": "ai-blocks-crm/1"}, method="GET")
    with (opener or urllib.request.urlopen)(req, timeout=20) as r:
        data = r.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("the calendar is too large to read at once")
    return read_text(data)


# ------------------------------------------------------------------ Meta lead forms
META_STD = {"full_name": "contact_name", "email": "email", "phone_number": "phone", "phone": "phone", "company_name": "brand_name",
            "company": "brand_name", "website": "website", "first_name": "first_name", "last_name": "last_name",
            "job_title": None, "city": None, "state": None, "country": None}
META_META = {"id", "created_time", "ad_id", "ad_name", "adset_id", "adset_name", "campaign_id", "campaign_name", "form_id",
             "form_name", "is_organic", "platform", "lead_status", "inbox_url"}


def _meta_lead(fields: dict, meta: dict) -> dict:
    d, extra = {}, []
    for k, v in fields.items():
        kl = str(k).strip().lower().replace(" ", "_")
        v = str(v or "").strip()
        if not v:
            continue
        if kl in META_STD:
            if META_STD[kl]:
                d[META_STD[kl]] = v
        elif kl not in META_META:
            extra.append(f"{str(k).replace('_', ' ').strip()}: {v}")
    if not d.get("contact_name") and (d.get("first_name") or d.get("last_name")):
        d["contact_name"] = f"{d.get('first_name', '')} {d.get('last_name', '')}".strip()
    d.pop("first_name", None), d.pop("last_name", None)
    src = [f"Form: {meta['form_name']}" if meta.get("form_name") else "", f"Campaign: {meta['campaign_name']}" if meta.get("campaign_name") else "",
           f"Ad: {meta['ad_name']}" if meta.get("ad_name") else ""]
    d["notes"] = "\n".join([*extra, *[s for s in src if s]])[:3000] or None
    d["source"] = "meta_ad"
    if not d.get("brand_name"):
        d["brand_name"] = d.get("contact_name") or "Meta lead"
    return d


def import_meta_csv(crm: CRM, text, by: str = "owner") -> dict:
    res = {"added": 0, "merged": 0, "skipped": 0, "errors": [], "ids": []}
    for i, row in enumerate(csv_rows(text), start=2):
        meta = {k: row.get(k, "") for k in META_META}
        d = _meta_lead(row, meta)
        if not (d.get("email") or d.get("phone")):
            res["skipped"] += 1
            continue
        try:
            lead, merged = crm.add_lead(d, by=by, external={"meta_lead": meta.get("id") or ""})
        except ValueError as e:
            res["errors"].append(f"row {i}: {e}")
            continue
        _tally(res, merged)
        res["ids"].append(lead["id"])
    return res


def parse_meta_lead(obj: dict) -> dict:
    """A lead object as Meta's Graph API returns it: {id, created_time, field_data: [{name, values: [..]}], ...}."""
    fields = {f.get("name"): ", ".join(str(x) for x in (f.get("values") or [])) for f in obj.get("field_data") or [] if f.get("name")}
    return _meta_lead(fields, obj)


def apply_meta_webhook(crm: CRM, payload: dict, by: str = "meta", fetch=None) -> dict:
    """Meta's leadgen webhook ({object: page, entry: [{changes: [{field: leadgen, value: {leadgen_id, ...}}]}]}) or a pasted
    lead object with field_data. The webhook carries only ids: fetch(leadgen_id) -> lead object (read-only) fills it in;
    without it the lead waits with a note."""
    if not isinstance(payload, dict):
        raise ValueError("send the webhook body as JSON")
    if payload.get("field_data"):
        lead, merged = crm.add_lead(parse_meta_lead(payload), by=by, external={"meta_lead": str(payload.get("id") or "")})
        return {"ok": True, "leads": [lead["id"]], "merged": int(merged), "waiting": 0}
    if payload.get("object") not in ("page", None) or "entry" not in payload:
        raise ValueError("not a Meta leadgen webhook")
    out = {"ok": True, "leads": [], "merged": 0, "waiting": 0}
    for e in payload.get("entry") or []:
        for ch in e.get("changes") or []:
            if ch.get("field") != "leadgen":
                continue
            v = ch.get("value") or {}
            lid = str(v.get("leadgen_id") or "")
            if not lid:
                continue
            obj = None
            if fetch is not None:
                try:
                    obj = fetch(lid)
                except Exception:  # noqa: BLE001  (a failed read leaves the lead waiting; it never breaks the webhook)
                    obj = None
            fetched = bool(obj and obj.get("field_data"))
            if fetched:
                d = parse_meta_lead(obj)
            else:
                d = {"brand_name": f"Meta lead {lid[-6:]}", "source": "meta_ad",
                     "notes": f"Meta lead form id {v.get('form_id') or '?'}, lead id {lid}. Open it in Meta Business Suite > Leads, "
                              "or add a read-only token (META_LEADS_ACCESS_TOKEN in agency/.env) so the app reads it."}
                out["waiting"] += 1
            with crm.db() as con:
                r = con.execute("SELECT id FROM leads WHERE external LIKE ?", (f'%"meta_lead": "{lid}"%',)).fetchone()
            if r:
                if fetched:   # a lead that waited for a token: fill it in now (the placeholder name and note go)
                    crm.update_lead(r["id"], {k: v for k, v in d.items() if k != "source"}, by=by)
                out["leads"].append(r["id"])
                continue
            lead, merged = crm.add_lead(d, by=by, external={"meta_lead": lid})
            out["leads"].append(lead["id"])
            out["merged"] += int(merged)
    return out


def meta_lead_fetcher(token: str, version: str = "v24.0", opener=None):
    """fetch(leadgen_id) -> lead object, one read-only GET to the Graph API per lead."""
    def fetch(lid: str) -> dict:
        if not re.fullmatch(r"\d{5,30}", lid):
            raise ValueError("bad lead id")
        url = f"https://graph.facebook.com/{version}/{lid}?fields=field_data,created_time,ad_name,campaign_name,form_id"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
        with (opener or urllib.request.urlopen)(req, timeout=20) as r:
            return json.loads(r.read(1_000_000))
    return fetch


# ------------------------------------------------------------------ webhook signatures
def calendly_signature_ok(raw: bytes, header: str | None, key: str | None, now: float | None = None, tolerance: int = 300) -> bool:
    """Calendly-Webhook-Signature: t=<unix>,v1=<hex hmac sha256 of "t.body">."""
    if not key or not header:
        return False
    parts = dict(p.split("=", 1) for p in str(header).split(",") if "=" in p)
    t, v1 = parts.get("t", ""), parts.get("v1", "")
    if not t.isdigit() or not v1:
        return False
    if abs((now or time.time()) - int(t)) > tolerance:
        return False
    want = hmac.new(key.encode(), f"{t}.".encode() + (raw or b""), hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, v1)


def meta_signature_ok(raw: bytes, header: str | None, app_secret: str | None) -> bool:
    """X-Hub-Signature-256: sha256=<hex hmac sha256 of the body with the app secret>."""
    if not app_secret or not header or not str(header).startswith("sha256="):
        return False
    want = hmac.new(app_secret.encode(), raw or b"", hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, str(header)[7:])
