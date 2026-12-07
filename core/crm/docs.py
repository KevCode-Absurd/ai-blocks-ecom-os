"""Proposals and contracts: templates with fields, a signing link, a simple e-signature, and the signed record.

    templates(crm)                        the built-in two (core/crm/templates/) plus the agency's own (agency/crm/templates/)
    create(crm, lead_id, kind, template, fields)   a draft, filled from the lead and the fields
    issue_link(crm, doc_id, base)         freezes the text, hashes it (sha256), makes a link token with an expiry, and a
                                          draft message the agency sends itself (the app never sends it)
    view(crm, token) / sign(crm, token, name, agree, ip, ...)   what the public page (core/crm/public.py) uses

A signature is: the typed full name, the "I agree" box, the time, a hash of the signer's IP address (never the address
itself), and the document's hash. The signed record is one HTML file in agency/crm/files/signed/, with its own hash.
This is a simple electronic signature. Whether it is enough for a given contract depends on the country; the screen
says so.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from core.crm.store import CRM, new_id, new_token, norm_email, now

BUILTIN = Path(__file__).with_name("templates")
FIELD = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
KINDS = ("proposal", "contract")
DEFAULT_FIELDS = {"situation": "", "scope": "", "fee": "", "fee_note": "", "start_date": "", "term_months": "3",
                  "notice_days": "30", "payment_days": "7", "other_terms": "None."}
OPTIONAL_FIELDS = {"fee_note", "other_terms"}   # may stay empty: the blank is simply left out
ESIGN_NOTE = ("This is a simple electronic signature: a typed name, an agree box, the time and a record of the document. "
              "Check that it suits your country and this kind of agreement.")


# ------------------------------------------------------------------ templates
def _tpl_dir(crm: CRM) -> Path:
    return crm.dir / "templates"


def templates(crm: CRM) -> list[dict]:
    out = []
    for kind in KINDS:
        p = BUILTIN / f"{kind}.md"
        out.append({"id": kind, "kind": kind, "title": "Standard " + kind, "builtin": True, "body": p.read_text(encoding="utf-8"),
                    "fields": sorted(set(FIELD.findall(p.read_text(encoding="utf-8"))))})
    d = _tpl_dir(crm)
    for p in sorted(d.glob("*.md")) if d.is_dir() else []:
        body = p.read_text(encoding="utf-8")
        kind = "contract" if p.stem.startswith("contract") else "proposal"
        out.append({"id": p.stem, "kind": kind, "title": p.stem.replace("-", " ").replace("_", " ").capitalize(), "builtin": False,
                    "body": body, "fields": sorted(set(FIELD.findall(body)))})
    return out


def save_template(crm: CRM, tid: str, body: str, kind: str, by: str = "owner") -> dict:
    """Save an agency template as agency/crm/templates/<kind>-<name>.md (the built-in two stay as they are)."""
    if kind not in KINDS:
        raise ValueError("kind is proposal or contract")
    name = re.sub(r"[^a-z0-9-]+", "-", str(tid or "").lower()).strip("-")[:40]
    if not name or name in KINDS:
        raise ValueError("give the template a short name")
    if not name.startswith(kind):
        name = f"{kind}-{name}"
    body = str(body or "")
    if len(body.strip()) < 20 or len(body) > 100_000:
        raise ValueError("the template is empty or too long")
    d = _tpl_dir(crm)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(body, encoding="utf-8")
    with crm.db() as con:
        crm.log(con, by, "template", name, "save", {"kind": kind, "chars": len(body)})
    return {"id": name}


def _template(crm: CRM, tid: str) -> dict:
    t = next((x for x in templates(crm) if x["id"] == tid), None)
    if not t:
        raise KeyError(f"no template {tid}")
    return t


def money(v, currency: str = "INR") -> str:
    if v in (None, ""):
        return ""
    v = float(v)
    sym = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(currency, currency + " ")
    if currency == "INR":
        s = f"{int(round(v)):d}"
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head) if head else ""
        return sym + (head + "," + tail if head else tail)
    return sym + f"{v:,.0f}"


def fill(body: str, values: dict) -> tuple[str, list[str]]:
    """Put each {{field}} in. Returns (text, the fields still empty)."""
    missing = []

    def rep(m):
        v = values.get(m.group(1))
        if v in (None, "") and m.group(1) in OPTIONAL_FIELDS:
            return ""
        if v in (None, ""):
            missing.append(m.group(1))
            return m.group(0)
        return str(v)
    return FIELD.sub(rep, body), sorted(set(missing))


def _values(crm: CRM, lead: dict, fields: dict) -> dict:
    st = crm.settings()
    cur = lead.get("currency") or st.get("currency") or "INR"
    v = {**DEFAULT_FIELDS, "agency_name": st.get("agency_name") or "", "brand_name": lead.get("brand_name") or "",
         "contact_name": lead.get("contact_name") or "", "email": lead.get("email") or "", "website": lead.get("website") or "",
         "today": date.today().strftime("%d %b %Y").lstrip("0"), "currency": cur,
         "fee": money(lead.get("deal_value"), cur) if lead.get("deal_value") else ""}
    for k, val in (fields or {}).items():
        if re.fullmatch(r"[a-z_][a-z0-9_]{0,40}", str(k)):
            v[k] = str(val if val is not None else "")[:4000]
    return v


# ------------------------------------------------------------------ markdown to HTML (small, escape first)
def md_html(md: str) -> str:
    out, para, lst = [], [], None

    def inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", s)
        return s

    def flush():
        nonlocal para, lst
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para = []
        if lst:
            tag, items = lst
            out.append(f"<{tag}>" + "".join(f"<li>{inline(i)}</li>" for i in items) + f"</{tag}>")
            lst = None
    for raw in str(md or "").replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            flush()
            n = len(m.group(1))
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
            continue
        m = re.match(r"^\s*([-*]|\d+\.)\s+(.*)$", line)
        if m:
            if para:
                out.append("<p>" + inline(" ".join(para)) + "</p>")
                para = []
            tag = "ol" if m.group(1)[0].isdigit() else "ul"
            if lst and lst[0] != tag:
                flush()
            lst = lst or (tag, [])
            lst[1].append(m.group(2))
            continue
        if not line.strip():
            flush()
            continue
        if lst:
            flush()
        para.append(line.strip())
    flush()
    return "\n".join(out)


def sha256(s: str | bytes) -> str:
    return hashlib.sha256(s.encode("utf-8") if isinstance(s, str) else s).hexdigest()


# ------------------------------------------------------------------ documents
def _doc(crm: CRM, doc_id: str) -> dict:
    with crm.db() as con:
        r = con.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not r:
        raise KeyError(f"no document {doc_id}")
    d = dict(r)
    d["fields"] = json.loads(d.get("fields") or "{}")
    return d


def public_doc(d: dict) -> dict:
    """A document for the console: the token is never part of it (the link is shown once, when it is made)."""
    out = {k: v for k, v in d.items() if k not in ("token", "signer_ip_hash")}
    out["has_link"] = bool(d.get("token"))
    return out


def documents(crm: CRM, lead_id: str | None = None) -> list[dict]:
    with crm.db() as con:
        q = ("SELECT d.*, l.brand_name, l.contact_name FROM documents d JOIN leads l ON l.id=d.lead_id"
             + (" WHERE d.lead_id=?" if lead_id else "") + " ORDER BY d.created_at DESC")
        rows = con.execute(q, (lead_id,) if lead_id else ()).fetchall()
    today = now()
    out = []
    for r in rows:
        d = public_doc({**dict(r), "fields": json.loads(r["fields"] or "{}")})
        d.pop("body_md", None)
        d["expired"] = d["status"] in ("sent", "viewed") and bool(d.get("expires_at")) and d["expires_at"] < today
        out.append(d)
    return out


def get(crm: CRM, doc_id: str) -> dict:
    d = _doc(crm, doc_id)
    out = public_doc(d)
    out["html"] = md_html(d["body_md"] or "")
    t = next((x for x in templates(crm) if x["id"] == d["template"]), None)
    _, out["missing"] = fill(t["body"], _values(crm, crm.get(d["lead_id"]), d["fields"])) if t and d["status"] == "draft" else (None, [])
    return out


def create(crm: CRM, lead_id: str, kind: str, template: str | None = None, fields: dict | None = None, by: str = "owner") -> dict:
    if kind not in KINDS:
        raise ValueError("kind is proposal or contract")
    lead = crm.get(lead_id)
    t = _template(crm, template or kind)
    body, missing = fill(t["body"], _values(crm, lead, fields or {}))
    did = new_id("D")
    title = f"{'Proposal' if kind == 'proposal' else 'Agreement'} for {lead['brand_name']}"
    with crm.db() as con:
        con.execute("INSERT INTO documents (id, lead_id, kind, template, title, body_md, fields, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (did, lead_id, kind, t["id"], title, body, json.dumps(fields or {}, ensure_ascii=False), "draft", now()))
        crm._activity(con, lead_id, "document", f"{title}: draft made", by=by)
        crm.log(con, by, "document", did, "create", {"lead": lead_id, "kind": kind, "template": t["id"]})
    return {**get(crm, did), "missing": missing}


def update(crm: CRM, doc_id: str, fields: dict, by: str = "owner") -> dict:
    d = _doc(crm, doc_id)
    if d["status"] != "draft":
        raise ValueError("only a draft can change; make a new one")
    t = _template(crm, d["template"])
    merged = {**d["fields"], **{k: v for k, v in (fields or {}).items()}}
    body, _ = fill(t["body"], _values(crm, crm.get(d["lead_id"]), merged))
    with crm.db() as con:
        con.execute("UPDATE documents SET fields=?, body_md=? WHERE id=?", (json.dumps(merged, ensure_ascii=False), body, doc_id))
        crm.log(con, by, "document", doc_id, "update", {"fields": sorted(fields or {})})
    return get(crm, doc_id)


def link_for(base: str, kind: str, token: str) -> str:
    return f"{(base or '').rstrip('/')}/p/{kind}/{token}"


def draft_message(lead: dict, kind: str, link: str, expires: str, agency: str) -> str:
    first = (lead.get("contact_name") or "").split(" ")[0] or "there"
    what = "proposal" if kind == "proposal" else "agreement"
    day = datetime.fromisoformat(expires).strftime("%d %b").lstrip("0")
    return (f"Hi {first},\n\nHere is the {what} for {lead.get('brand_name')}: {link}\n\n"
            f"Read it, then type your full name at the end to sign. The link works until {day}.\n"
            f"Any questions, just reply here.\n\n{agency or 'Thanks'}")


def issue_link(crm: CRM, doc_id: str, base: str, by: str = "owner", days: int | None = None) -> dict:
    """Freeze the text, hash it and make the signing link. A second call makes a new link; the old one stops working."""
    d = _doc(crm, doc_id)
    if d["status"] in ("signed", "void"):
        raise ValueError(f"this document is {d['status']}")
    unfilled = sorted(set(FIELD.findall(d["body_md"] or "")))
    if unfilled:
        raise ValueError("fill these fields first: " + ", ".join(unfilled))
    st = crm.settings()
    days = int(days or st.get("sign_days") or 14)
    token, exp = new_token(), (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")
    h = sha256(d["body_md"])
    lead = crm.get(d["lead_id"])
    with crm.db() as con:
        con.execute("UPDATE documents SET token=?, expires_at=?, doc_hash=?, status='sent', sent_at=? WHERE id=?",
                    (token, exp, h, now(), doc_id))
        crm._activity(con, d["lead_id"], "document", f"{d['title']}: signing link made (until {exp[:10]})", by=by)
        crm.log(con, by, "document", doc_id, "link", {"expires": exp, "doc_hash": h})
        if d["kind"] == "proposal" and lead["stage"] in ("new", "booked", "discovery", "audit"):
            con.execute("UPDATE leads SET stage='proposal', stage_at=?, updated_at=? WHERE id=?", (now(), now(), d["lead_id"]))
            crm._activity(con, d["lead_id"], "stage", "Moved to Proposal sent", by=by)
    link = link_for(base, "sign", token)
    return {"link": link, "expires_at": exp, "doc_hash": h,
            "message": draft_message(lead, d["kind"], link, exp, st.get("agency_name") or ""),
            "local_only": not (st.get("public_url") or "").startswith("https://")}


def void(crm: CRM, doc_id: str, by: str = "owner") -> dict:
    d = _doc(crm, doc_id)
    if d["status"] == "signed":
        raise ValueError("a signed document cannot be voided here; agree an end in writing")
    with crm.db() as con:
        con.execute("UPDATE documents SET status='void', token=NULL WHERE id=?", (doc_id,))
        crm._activity(con, d["lead_id"], "document", f"{d['title']}: voided", by=by)
        crm.log(con, by, "document", doc_id, "void", {})
    return {"ok": True}


# ------------------------------------------------------------------ the public side
def by_token(crm: CRM, token: str) -> dict | None:
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", token):
        return None
    with crm.db() as con:
        r = con.execute("SELECT * FROM documents WHERE token=?", (token,)).fetchone()
    if not r or not secrets.compare_digest(r["token"], token):
        return None
    d = dict(r)
    d["fields"] = json.loads(d.get("fields") or "{}")
    return d


def view(crm: CRM, token: str) -> dict | None:
    """The one document a link opens, or None. Marks it viewed the first time."""
    d = by_token(crm, token)
    if d is None or d["status"] == "void":
        return None
    d["expired"] = d["status"] != "signed" and bool(d.get("expires_at")) and d["expires_at"] < now()
    if d["status"] == "sent" and not d["expired"]:
        with crm.db() as con:
            con.execute("UPDATE documents SET status='viewed', viewed_at=? WHERE id=? AND status='sent'", (now(), d["id"]))
            crm._activity(con, d["lead_id"], "document", f"{d['title']}: opened by the prospect", by="prospect")
            crm.log(con, "prospect", "document", d["id"], "view", {})
        d["status"] = "viewed"
    return d


def salt(crm: CRM) -> bytes:
    p = crm.dir / ".salt"
    if not p.exists():
        p.write_text(secrets.token_hex(32), encoding="utf-8")
    return bytes.fromhex(p.read_text(encoding="utf-8").strip())


def ip_hash(crm: CRM, ip: str) -> str:
    return hashlib.sha256(salt(crm) + str(ip or "").encode()).hexdigest()


def sign(crm: CRM, token: str, name: str, agree: bool, ip: str, email: str = "", user_agent: str = "") -> dict:
    d = by_token(crm, token)
    if d is None or d["status"] == "void":
        raise PermissionError("This link is not valid.")
    if d["status"] == "signed":
        raise ValueError("This document is already signed.")
    if d.get("expires_at") and d["expires_at"] < now():
        raise ValueError("This link has expired. Ask for a new one.")
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    if len(re.findall(r"[^\W\d_]", name)) < 3 or len(name) > 120:
        raise ValueError("Type your full name to sign.")
    if not agree:
        raise ValueError("Tick the box to agree.")
    em = norm_email(email)
    if email and not em:
        raise ValueError("That email does not look right.")
    if sha256(d["body_md"]) != d["doc_hash"]:
        raise ValueError("This document changed after the link was made. Ask for a new link.")
    at = datetime.now().astimezone().isoformat(timespec="seconds")
    iph = ip_hash(crm, ip)
    record = record_html(crm, d, name, em, at, iph, str(user_agent or "")[:200])
    rec_hash = sha256(record)
    folder = crm.files / "signed"
    folder.mkdir(parents=True, exist_ok=True)
    rel = f"files/signed/{d['id']}.html"
    (crm.dir / rel).write_text(record, encoding="utf-8")
    with crm.db() as con:
        con.execute("UPDATE documents SET status='signed', signed_at=?, signer_name=?, signer_email=?, signer_ip_hash=?, record=?, "
                    "record_hash=? WHERE id=?", (at, name, em or None, iph, rel, rec_hash, d["id"]))
        crm._activity(con, d["lead_id"], "document", f"{d['title']}: signed by {name}", by="prospect")
        crm.log(con, "prospect", "document", d["id"], "sign", {"doc_hash": d["doc_hash"], "record_hash": rec_hash, "at": at})
        lead = con.execute("SELECT stage FROM leads WHERE id=?", (d["lead_id"],)).fetchone()
        target = "won" if d["kind"] == "contract" else "negotiation"
        move = lead and ((target == "won" and lead["stage"] != "won")
                         or (target == "negotiation" and lead["stage"] not in ("negotiation", "won")))
        if move:
            con.execute("UPDATE leads SET stage=?, stage_at=?, updated_at=? WHERE id=?", (target, now(), now(), d["lead_id"]))
            crm._activity(con, d["lead_id"], "stage", f"Moved to {'Won' if target == 'won' else 'Negotiation'} (signed)", by="prospect")
    onboarding = None
    if d["kind"] == "contract":
        from core.crm import onboard
        onboarding = onboard.ensure(crm, d["lead_id"], by="prospect")
    return {"ok": True, "doc_id": d["id"], "signed_at": at, "record_hash": rec_hash,
            "onboard_token": onboarding["token"] if onboarding else None}


def record_html(crm: CRM, d: dict, name: str, email: str, at: str, iph: str, ua: str) -> str:
    st = crm.settings()
    rows = [("Signed by", name), ("Email", email or "not given"), ("Signed at", at), ("Document", d["title"]),
            ("Document hash (sha256)", d["doc_hash"]), ("IP address hash (sha256, salted)", iph), ("Browser", ua or "not given"),
            ("Link made", (d.get("sent_at") or "")), ("How", "Typed full name and ticked I agree")]
    tr = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>" for k, v in rows)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Signed: {html.escape(d['title'])}</title>
<style>body{{font:15px/1.6 Inter,system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 20px;color:#111}}
h1{{font-size:22px}}h2{{font-size:17px;margin-top:28px}}table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{text-align:left;padding:6px 8px;border-top:1px solid #ddd;vertical-align:top}}th{{width:38%;font-weight:600}}
td{{word-break:break-all}}.sig{{margin-top:36px;padding:16px;border:1px solid #111;border-radius:8px}}.note{{color:#555;font-size:12px}}</style>
</head><body>
{md_html(d['body_md'])}
<div class="sig"><h2>Signature record</h2><table>{tr}</table>
<p class="note">{html.escape(ESIGN_NOTE)} {html.escape(st.get('agency_name') or '')}</p></div>
</body></html>"""


def record(crm: CRM, doc_id: str) -> tuple[bytes, str]:
    d = _doc(crm, doc_id)
    if d["status"] != "signed" or not d.get("record"):
        raise ValueError("not signed yet")
    p = (crm.dir / d["record"]).resolve()
    if crm.dir.resolve() not in p.parents:
        raise ValueError("bad record path")
    data = p.read_bytes()
    return data, f"signed-{d['kind']}-{d['id']}.html"
