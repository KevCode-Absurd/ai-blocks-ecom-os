"""The pages a prospect or client opens without the console password, and the two webhooks. serve.py sends every
/p/... request here before its sign-in gate.

    GET  /p/sign/<token>                 one proposal or contract, and the form to sign it
    POST /p/sign/<token>                 sign (typed full name + agree box)
    GET  /p/sign/<token>/record          the signed record (HTML), once signed
    GET  /p/onboard/<token>              the access checklist for one new client
    POST /p/onboard/<token>/<item>/<way> what the client gives for one item (keys go to clients/<brand>/.env only)
    POST /p/hook/calendly                Calendly webhook (signed with CALENDLY_WEBHOOK_SIGNING_KEY in agency/.env)
    GET|POST /p/hook/meta                Meta leadgen webhook (META_WEBHOOK_VERIFY_TOKEN, META_APP_SECRET in agency/.env)
    POST /p/hook/calls/<source>/<secret> a finished call from Fathom, tl;dv, Otter, Read.ai, Fireflies or Zapier
                                         (CALLS_WEBHOOK_SECRET in agency/.env; refused until recording consent is on)

A link shows only its own document or checklist: nothing else in the console is reachable from it. Pages are plain
HTML forms (no script), never cached, never indexed, and send no referrer. A value the client pastes is never written
into a page, a log or the CRM database.
"""

from __future__ import annotations

import hmac
import html
import json
import re
import threading
import time
from collections import deque
from email.parser import BytesParser
from email.policy import default as email_default
from pathlib import Path
from urllib.parse import parse_qs

from core.crm import docs, envfile, install_mode, intake, onboard, sources
from core.crm.store import CRM

MAX_BODY = 12_000_000
HEADERS = [("X-Robots-Tag", "noindex, nofollow"), ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff"),
           ("X-Frame-Options", "DENY"), ("Cache-Control", "no-store"),
           ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; "
                                       "frame-ancestors 'none'; base-uri 'none'")]
_hits: dict[str, deque] = {}
_hits_lock = threading.Lock()


def allowed(ip: str, kind: str, now: float | None = None) -> bool:
    """A few requests a minute per address: 120 page views and 30 posts in 10 minutes."""
    limit = {"get": 120, "post": 30}[kind]
    t = now or time.time()
    with _hits_lock:
        q = _hits.setdefault(f"{kind}:{ip}", deque())
        while q and t - q[0] > 600:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(t)
        return True


# ------------------------------------------------------------------ page shell
CSS = """
:root{--bg:#fff;--panel:#fff;--ink:#0b0b0c;--muted:#5d5d66;--line:#e6e6ea;--soft:#f5f5f7;--accent:#5b4fe0}
@media (prefers-color-scheme:dark){:root{--bg:#0b0b0c;--panel:#111113;--ink:#f2f2f4;--muted:#9a9aa3;--line:#26262b;--soft:#18181b;--accent:#8f86ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;
font-feature-settings:"tnum"}main{max-width:760px;margin:0 auto;padding:32px 16px 64px}
header{display:flex;align-items:center;gap:10px;padding-bottom:16px;border-bottom:1px solid var(--line);margin-bottom:24px}
header b{font-weight:600}header span{color:var(--muted);font-size:13px}
h1{font-size:22px;font-weight:600;margin:0 0 8px}h2{font-size:17px;font-weight:600;margin:24px 0 8px}h3{font-size:15px;font-weight:600}
.doc{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:20px 24px}
.card{border:1px solid var(--line);border-radius:8px;padding:16px;margin:12px 0;background:var(--panel)}
.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.grow{flex:1}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--muted)}.dot.ok{background:var(--accent)}
.muted{color:var(--muted);font-size:13px}.note{font-size:12px;color:var(--muted)}
label{display:block;font-size:13px;font-weight:500;margin:10px 0 4px}
input[type=text],input[type=email],input[type=password],input[type=url],input[type=file]{width:100%;padding:9px 11px;border:1px solid var(--line);
border-radius:6px;background:var(--soft);color:var(--ink);font:inherit}
input:focus{outline:2px solid var(--accent);outline-offset:1px}
.check{display:flex;gap:8px;align-items:flex-start;font-weight:400}.check input{margin-top:5px}
button{margin-top:14px;padding:9px 16px;border-radius:6px;border:1px solid var(--ink);background:var(--ink);color:var(--bg);font:600 14px Inter,system-ui,sans-serif;cursor:pointer}
details{border-top:1px solid var(--line);padding:10px 0}details summary{cursor:pointer;font-weight:500}
ol{padding-left:20px}.err{border:1px solid var(--ink);border-radius:6px;padding:10px 12px;margin:10px 0;font-weight:500}
.ok-msg{border:1px solid var(--accent);border-radius:6px;padding:10px 12px;margin:10px 0}
.bar{height:6px;border-radius:3px;background:var(--line);overflow:hidden;margin:8px 0 4px}.bar i{display:block;height:100%;background:var(--accent)}
a{color:var(--ink)}
"""


def page(title: str, body: str, agency: str = "") -> bytes:
    head = f"<header><b>{html.escape(agency or 'Your agency')}</b><span>{html.escape(title)}</span></header>"
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="robots" content="noindex,nofollow"><title>{html.escape(title)}</title><style>{CSS}</style></head>'
            f"<body><main>{head}{body}</main></body></html>").encode("utf-8")


def _msg(title: str, text: str, agency: str, code: int = 404):
    return code, page(title, f"<h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>", agency), "text/html", HEADERS


# ------------------------------------------------------------------ signing
def sign_page(crm: CRM, token: str, error: str = "", name: str = "", email: str = ""):
    st = crm.settings()
    agency = st.get("agency_name") or ""
    d = docs.view(crm, token)
    if d is None:
        return _msg("Link not valid", "This link is not valid any more. Ask the person who sent it for a new one.", agency)
    what = "proposal" if d["kind"] == "proposal" else "agreement"
    body = [f'<div class="doc">{docs.md_html(d["body_md"])}</div>']
    if d["status"] == "signed":
        body.append(f'<div class="card"><h2>Signed</h2><p>Signed by {html.escape(d["signer_name"] or "")} on '
                    f'{html.escape((d["signed_at"] or "")[:16].replace("T", " at "))}.</p>'
                    f'<p class="muted">Document hash (sha256): {html.escape(d["doc_hash"] or "")}</p>'
                    f'<p><a href="/p/sign/{html.escape(token)}/record">Download your signed copy</a></p>')
        if d["kind"] == "contract":
            with crm.db() as con:
                o = con.execute("SELECT token FROM onboarding WHERE lead_id=? AND status IN ('open','ready') ORDER BY created_at DESC LIMIT 1",
                                (d["lead_id"],)).fetchone()
            if o and o["token"]:
                body.append(f'<p><b>Next step:</b> <a href="/p/onboard/{html.escape(o["token"])}">give us access</a>. '
                            "It takes about 15 minutes.</p>")
        body.append("</div>")
        return 200, page(d["title"], "".join(body), agency), "text/html", HEADERS
    if d.get("expired"):
        return _msg("Link expired", f"This link has expired. Ask {agency or 'us'} for a new one.", agency, 410)
    err = f'<div class="err" role="alert">{html.escape(error)}</div>' if error else ""
    body.append(f"""<form class="card" method="post" action="/p/sign/{html.escape(token)}">
<h2>Sign this {what}</h2>{err}
<label for="n">Your full name</label><input id="n" type="text" name="name" autocomplete="name" required maxlength="120" value="{html.escape(name)}">
<label for="e">Your email (optional)</label><input id="e" type="email" name="email" autocomplete="email" maxlength="200" value="{html.escape(email)}">
<label class="check"><input type="checkbox" name="agree" value="1" required> I have read this {what} and I agree to it. Typing my name is my signature.</label>
<button type="submit">Sign</button>
<p class="note">{html.escape(docs.ESIGN_NOTE)} We keep the time, a scrambled form of your internet address and a fingerprint (hash) of this
document. Document hash: {html.escape(d["doc_hash"] or "")}</p></form>""")
    return 200, page(d["title"], "".join(body), agency), "text/html", HEADERS


def sign_post(crm: CRM, token: str, form: dict, ip: str, ua: str):
    name, email = form.get("name", ""), form.get("email", "")
    try:
        docs.sign(crm, token, name, form.get("agree") in ("1", "on", "yes"), ip, email, ua)
    except PermissionError:
        return _msg("Link not valid", "This link is not valid any more.", crm.settings().get("agency_name") or "")
    except ValueError as e:
        code, body, ctype, hd = sign_page(crm, token, str(e), name, email)
        return 400 if code == 200 else code, body, ctype, hd
    return 303, b"", "text/html", [*HEADERS, ("Location", f"/p/sign/{token}")]


# ------------------------------------------------------------------ onboarding
STATUS_WORD = {"not_started": "Not started", "sent": "Requested", "received": "Received", "verified": "Verified", "not_needed": "Not needed"}


def onboard_page(crm: CRM, token: str, error: dict | None = None, ok: str = ""):
    st = crm.settings()
    agency = st.get("agency_name") or ""
    o = onboard.by_token(crm, token)
    if o is None:
        return _msg("Link not valid", "This link is not valid any more. Ask the person who sent it for a new one.", agency)
    if o["expired"]:
        return _msg("Link expired", f"This link has expired. Ask {agency or 'us'} for a new one.", agency, 410)
    state = {x["id"]: x for x in onboard.items_state(o)}
    req = [i for i in onboard.ITEMS if i["required"]]
    have = sum(state[i["id"]]["status"] in ("received", "verified") for i in req)
    out = [f"<h1>Give {html.escape(agency or 'us')} access</h1>",
           f'<p class="muted">For {html.escape(o["brand_name"] or "")}. Start with the first three. Everything is read-only: nothing in your '
           "accounts changes without your yes. Keys you paste are saved on our system only and never shown again.</p>",
           f'<div class="bar" aria-hidden="true"><i style="width:{round(100 * have / len(req))}%"></i></div>'
           f'<p class="muted">{have} of {len(req)} needed items in</p>']
    if ok and ok in onboard.ITEM:
        out.append(f'<div class="ok-msg" role="status">Thanks. {html.escape(onboard.ITEM[ok]["title"])} is in.</div>')
    for it in onboard.spec(st):
        s = state[it["id"]]
        done = s["status"] in ("received", "verified")
        tag = "Needed" if it["required"] else "If you use it"
        out.append(f'<section class="card" id="{it["id"]}"><div class="row"><span class="dot{" ok" if done else ""}" aria-hidden="true"></span>'
                   f'<h3 class="grow" style="margin:0">{html.escape(it["title"])}</h3><span class="muted">{tag} · {STATUS_WORD[s["status"]]}</span></div>'
                   f'<p class="muted">{html.escape(it["why"])}</p>')
        if error and error.get("item") == it["id"]:
            out.append(f'<div class="err" role="alert">{html.escape(error["text"])}</div>')
        if s["status"] == "not_needed":
            out.append("</section>")
            continue
        for w in it["ways"]:
            multipart = any(f["kind"] == "file" for f in w["fields"])
            opened = " open" if (len(it["ways"]) == 1 and not done) or (error and error.get("item") == it["id"] and error.get("way") == w["id"]) else ""
            fields = []
            for f in w["fields"]:
                fid = f"{it['id']}-{w['id']}-{f['name']}"
                req_attr = " required" if f["required"] else ""
                if f["kind"] == "file":
                    fields.append(f'<label for="{fid}">{html.escape(f["label"])}</label><input id="{fid}" type="file" name="{f["name"]}" '
                                  f'accept=".csv,.tsv,.xlsx,.xls"{req_attr}>')
                elif f["secret"]:
                    fields.append(f'<label for="{fid}">{html.escape(f["label"])}</label><input id="{fid}" type="password" name="{f["name"]}" '
                                  f'autocomplete="off" spellcheck="false"{req_attr}>')
                else:
                    fields.append(f'<label for="{fid}">{html.escape(f["label"])}{"" if f["required"] else " (optional)"}</label>'
                                  f'<input id="{fid}" type="text" name="{f["name"]}" placeholder="{html.escape(f["placeholder"])}" '
                                  f'autocomplete="off"{req_attr}>')
            if w.get("confirm"):
                fields.append(f'<label class="check"><input type="checkbox" name="confirm" value="1" required> {html.escape(w["confirm"])}</label>')
            steps = "".join(f"<li>{html.escape(x)}</li>" for x in w["steps"])
            enc = ' enctype="multipart/form-data"' if multipart else ""
            out.append(f'<details{opened}><summary>{html.escape(w["label"])}</summary><ol>{steps}</ol>'
                       f'<form method="post" action="/p/onboard/{html.escape(token)}/{it["id"]}/{w["id"]}"{enc}>{"".join(fields)}'
                       f'<button type="submit">{"Send again" if done else "Send"}</button></form></details>')
        out.append("</section>")
    out.append('<p class="note">Questions? Reply to the message this link came in. You can come back to this page any time until the link expires.</p>')
    return 200, page("Access checklist", "".join(out), agency), "text/html", HEADERS


def onboard_post(crm: CRM, token: str, item: str, way: str, form: dict, files: dict):
    try:
        onboard.submit(crm, token, item, way, form, files)
    except PermissionError:
        return _msg("Link not valid", "This link is not valid any more.", crm.settings().get("agency_name") or "")
    except ValueError as e:
        code, body, ctype, hd = onboard_page(crm, token, {"item": item, "way": way, "text": str(e)})
        return 400 if code == 200 else code, body, ctype, hd
    return 303, b"", "text/html", [*HEADERS, ("Location", f"/p/onboard/{token}?ok={item}#{item}")]


# ------------------------------------------------------------------ bodies
def parse_form(raw: bytes, ctype: str) -> tuple[dict, dict]:
    """(fields, files) from a urlencoded or multipart/form-data body."""
    ctype = ctype or ""
    if ctype.startswith("multipart/form-data"):
        msg = BytesParser(policy=email_default).parsebytes(b"Content-Type: " + ctype.encode("latin-1", "replace") +
                                                           b"\r\nMIME-Version: 1.0\r\n\r\n" + raw)
        fields, files = {}, {}
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            data = part.get_payload(decode=True) or b""
            fn = part.get_filename()
            if fn is not None:
                if fn and data:
                    files[name] = {"filename": fn, "data": data}
            else:
                fields[name] = data.decode("utf-8", "replace")
        return fields, files
    q = parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
    return {k: v[-1] for k, v in q.items()}, {}


# ------------------------------------------------------------------ routing
def handle_get(repo: Path, path: str, query: dict, ip: str):
    """(status, body bytes, content type, headers)."""
    if not allowed(ip, "get"):
        return 429, page("Slow down", "<p>Too many requests. Wait a few minutes.</p>"), "text/html", HEADERS
    if install_mode(repo) != "agency":   # a founder install has no CRM, so no public pages (and no CRM folder is made)
        return _msg("Not found", "There is nothing here.", "")
    crm = CRM(repo)
    m = re.fullmatch(r"/p/sign/([A-Za-z0-9_-]{20,100})(/record)?", path)
    if m:
        if m.group(2):
            d = docs.by_token(crm, m.group(1))
            if not d or d["status"] != "signed":
                return _msg("Not signed yet", "There is no signed copy for this link yet.", crm.settings().get("agency_name") or "")
            data, fname = docs.record(crm, d["id"])
            return 200, data, "text/html", [*HEADERS, ("Content-Disposition", f'attachment; filename="{fname}"')]
        return sign_page(crm, m.group(1))
    m = re.fullmatch(r"/p/onboard/([A-Za-z0-9_-]{20,100})", path)
    if m:
        return onboard_page(crm, m.group(1), ok=str(query.get("ok") or ""))
    if path == "/p/hook/meta":
        tok = envfile.read_one(envfile.agency_env(repo), "META_WEBHOOK_VERIFY_TOKEN")
        if tok and query.get("hub.mode") == "subscribe" and query.get("hub.verify_token") == tok:
            return 200, str(query.get("hub.challenge") or "").encode()[:200], "text/plain", HEADERS
        return 403, b"", "text/plain", HEADERS
    return _msg("Not found", "There is nothing here.", crm.settings().get("agency_name") or "")


def handle_post(repo: Path, path: str, raw: bytes, headers, ip: str):
    if not allowed(ip, "post"):
        return 429, page("Slow down", "<p>Too many tries. Wait a few minutes.</p>"), "text/html", HEADERS
    if len(raw or b"") > MAX_BODY:
        return 413, page("Too large", "<p>That is too large to send.</p>"), "text/html", HEADERS
    if path.startswith("/p/hook/"):
        return _hook(repo, path, raw, headers)
    if install_mode(repo) != "agency":
        return _msg("Not found", "There is nothing here.", "")
    crm = CRM(repo)
    form, files = parse_form(raw or b"", headers.get("Content-Type") or "")
    m = re.fullmatch(r"/p/sign/([A-Za-z0-9_-]{20,100})", path)
    if m:
        return sign_post(crm, m.group(1), form, ip, headers.get("User-Agent") or "")
    m = re.fullmatch(r"/p/onboard/([A-Za-z0-9_-]{20,100})/([a-z_]{2,20})/([a-z_]{2,20})", path)
    if m:
        return onboard_post(crm, m.group(1), m.group(2), m.group(3), form, files)
    return _msg("Not found", "There is nothing here.", crm.settings().get("agency_name") or "")


def _json(code: int, d: dict):
    return code, json.dumps(d).encode(), "application/json", HEADERS


def _hook(repo: Path, path: str, raw: bytes, headers):
    if install_mode(repo) != "agency":
        return _json(404, {"error": "not found"})
    env = envfile.agency_env(repo)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return _json(400, {"error": "send JSON"})
    crm = CRM(repo)
    m = re.fullmatch(r"/p/hook/calls/([a-z_]{2,20})/([A-Za-z0-9_-]{16,128})", path)
    if m:
        return _calls_hook(crm, env, m.group(1), m.group(2), payload)
    if path == "/p/hook/calendly":
        key = envfile.read_one(env, "CALENDLY_WEBHOOK_SIGNING_KEY")
        if not key:
            return _json(403, {"error": "Calendly webhooks are off: add CALENDLY_WEBHOOK_SIGNING_KEY to agency/.env"})
        if not intake.calendly_signature_ok(raw, headers.get("Calendly-Webhook-Signature"), key):
            return _json(403, {"error": "bad signature"})
        try:
            r = intake.apply_calendly(crm, payload, by="calendly")
        except ValueError as e:
            return _json(200, {"ok": False, "ignored": str(e)[:120]})
        return _json(200, {"ok": True, "status": r.get("status")})
    if path == "/p/hook/meta":
        secret = envfile.read_one(env, "META_APP_SECRET")
        if not secret:
            return _json(403, {"error": "Meta webhooks are off: add META_APP_SECRET to agency/.env"})
        if not intake.meta_signature_ok(raw, headers.get("X-Hub-Signature-256"), secret):
            return _json(403, {"error": "bad signature"})
        tok = envfile.read_one(env, "META_LEADS_ACCESS_TOKEN")
        try:
            r = intake.apply_meta_webhook(crm, payload, by="meta", fetch=intake.meta_lead_fetcher(tok) if tok else None)
        except ValueError as e:
            return _json(200, {"ok": False, "ignored": str(e)[:120]})
        return _json(200, {"ok": True, "leads": len(r["leads"])})
    return _json(404, {"error": "not found"})


def _calls_hook(crm: CRM, env, source: str, secret: str, payload):
    """A recorder posts a finished call. The secret in the address must match CALLS_WEBHOOK_SECRET; nothing is sent back
    but ok or an error, and the transcript is scored with the rules (Claude scoring is a click in the console)."""
    want = envfile.read_one(env, "CALLS_WEBHOOK_SECRET") or ""
    if not want or not hmac.compare_digest(want.encode(), secret.encode()):
        return _json(403, {"error": "bad or missing secret"})
    if not crm.settings().get("recording_consent"):
        return _json(403, {"error": "call recording is off: confirm consent in the console (Calls > Sources) first"})
    if source not in sources.SOURCES or source in ("upload", "audio", "demo"):
        return _json(404, {"error": "unknown source"})
    try:
        p = sources._from_json(payload, source, "")
        p["source"] = source
        r = sources.ingest(crm, p, by=f"webhook:{source}")
    except ValueError as e:
        return _json(200, {"ok": False, "ignored": str(e)[:160]})
    return _json(200, {"ok": r["ok"], "new": r.get("new", False), "matched": bool(r.get("lead"))})

