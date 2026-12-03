"""The agency CRM through the console server (core/console/crm_routes.py, the /p/ pages in serve.py, core/crm/public.py):
agency installs get the routes, founder installs only the checklist; the signing page and the access page open with no
console password and show one document or one checklist; a pasted key goes to the client's .env and never comes back in
a page, a reply or the CRM; webhooks need their keys and a good signature; strangers through the tunnel cannot reach the
CRM API. Temp brands only; made-up names."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import time
import urllib.parse

import pytest

from core.console import access, desk_routes
from core.crm import docs, onboard, public
from core.crm.store import CRM
from core.test.test_console_access import _call, _server, brand  # noqa: F401  (fixture)

CF = {"Host": "console.example.com", "Cf-Connecting-Ip": "203.0.113.7", "Cf-Ray": "abc", "X-Forwarded-Proto": "https"}
PW = "correct horse battery"
SECRET = "shpat_FAKE0123456789abcdefTEST"


@pytest.fixture(autouse=True)
def _fresh_limits():
    public._hits.clear()
    yield
    public._hits.clear()


@pytest.fixture
def agency(brand):
    repo = brand.parents[1]
    (repo / "agency").mkdir(exist_ok=True)
    (repo / "agency" / "brands.yaml").write_text("version: 1\nmode: agency\nbrands:\n- id: brand-x\n  label: Brand X\n  currency: INR\n",
                                                 encoding="utf-8")
    return brand


def _form(srv, path, fields, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
    body = urllib.parse.urlencode(fields).encode()
    c.request("POST", path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded", **(headers or {})})
    r = c.getresponse()
    out = (r.status, r.read().decode(errors="replace"), dict(r.getheaders()))
    c.close()
    return out


def _get(srv, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
    c.request("GET", path, headers=headers or {})
    r = c.getresponse()
    out = (r.status, r.read().decode(errors="replace"), dict(r.getheaders()))
    c.close()
    return out


# ------------------------------------------------------------------ modes
def test_founder_install_has_no_crm_but_has_the_checklist(brand, monkeypatch):
    srv = _server(brand, monkeypatch, stub=False)
    s, d, _ = _call(srv, "GET", "/api/desk/crm/today")
    assert s == 400 and "agency" in d["error"]
    s, d, _ = _call(srv, "GET", "/api/desk/crm/meta")
    assert s == 200 and d["mode"] == "founder" and not d["enabled"] and "settings" not in d
    s, d, _ = _call(srv, "GET", "/api/desk/crm/checklist")
    assert s == 200 and d["mode"] == "founder" and d["items"] and "ready" in d
    s, page, _ = _get(srv, "/p/sign/" + "a" * 43)
    assert s == 404
    assert not (brand.parents[1] / "agency" / "crm").exists()                                # no CRM folder made
    s, d, _ = _call(srv, "GET", "/api/brand")
    assert d["install"] == "founder"


def test_agency_routes_work_and_roles_are_set(agency, monkeypatch):
    srv = _server(agency, monkeypatch, stub=False)
    s, d, _ = _call(srv, "GET", "/api/brand")
    assert d["install"] == "agency"
    s, d, _ = _call(srv, "GET", "/api/desk/crm/meta")
    assert s == 200 and d["enabled"] and len(d["stages"]) == 9 and d["log"]["ok"]
    assert set(d["agency_keys"]) >= {"FIREFLIES_API_KEY", "CALENDLY_WEBHOOK_SIGNING_KEY"} and not any(d["agency_keys"].values())
    s, d, _ = _call(srv, "POST", "/api/desk/crm/lead/add", {"lead": {"brand_name": "Lumen Skin", "email": "asha@lumen.example", "deal_value": 90000}})
    assert s == 200 and not d["merged"]
    lid = d["lead"]["id"]
    s, d, _ = _call(srv, "POST", "/api/desk/crm/import", {"kind": "csv", "text": "brand,email\nLumen,ravi@lumen.example\nOak Coffee,a@oak.example\n"})
    assert s == 200 and d["added"] == 1 and d["merged"] == 1
    s, d, _ = _call(srv, "GET", "/api/desk/crm/leads?quick=open")
    assert s == 200 and d["total"] == 2
    s, d, _ = _call(srv, "GET", "/api/desk/crm/lead?id=" + lid)
    assert s == 200 and d["lead"]["brand_name"] == "Lumen Skin" and "events" in d
    s, d, _ = _call(srv, "GET", "/api/desk/crm/today")
    assert s == 200 and d["numbers"]["open"] == 2
    s, d, _ = _call(srv, "POST", "/api/desk/crm/transcript/add", {"lead_id": lid, "content": "Asha: we spend 2 lakh a month. Me: next step, I send the audit."})
    assert s == 200
    s, d, _ = _call(srv, "POST", "/api/desk/crm/transcript/analyse", {"id": d["id"]})
    assert s == 200 and d["analysis"]["method"] == "rules"
    assert desk_routes.post_role("desk/crm/lead/add") == "editor"
    for p in ("desk/crm/settings", "desk/crm/lead/delete", "desk/crm/onboarding/create_client", "desk/crm/template/save", "desk/crm/onboarding/cancel"):
        assert desk_routes.post_role(p) == "owner", p
    s, d, _ = _call(srv, "POST", "/api/desk/crm/settings", {"patch": {"public_url": "ftp://x"}})
    assert s == 400


def test_strangers_through_the_tunnel_cannot_reach_the_crm_api(agency, monkeypatch):
    srv = _server(agency, monkeypatch, stub=False)
    access.set_password(agency, PW)
    s, _, _ = _call(srv, "GET", "/api/desk/crm/leads", headers=CF)
    assert s in (302, 401, 403)
    s, _, _ = _call(srv, "POST", "/api/desk/crm/lead/add", {"lead": {"brand_name": "X"}}, headers=CF)
    assert s in (401, 403)


# ------------------------------------------------------------------ the signing page
def _doc_link(repo, public_url="https://crm.northmedia.example"):
    crm = CRM(repo)
    crm.set_settings({"agency_name": "North Media", "public_url": public_url}, by="test")
    lead, _ = crm.add_lead({"brand_name": "Kestrel Candles", "contact_name": "Neha Shah", "email": "neha@kestrel.example"}, by="test")
    d = docs.create(crm, lead["id"], "contract", fields={"situation": "x", "scope": "- Meta ads", "fee": "₹90,000", "start_date": "2026-12-15"}, by="test")
    link = docs.issue_link(crm, d["id"], public_url, by="test")
    return crm, lead, d, link["link"].rsplit("/", 1)[1]


def test_signing_page_needs_no_password_and_signs(agency, monkeypatch):
    srv = _server(agency, monkeypatch, stub=False)
    access.set_password(agency, PW)
    crm, lead, d, token = _doc_link(agency.parents[1])
    s, page, h = _get(srv, f"/p/sign/{token}", headers=CF)
    assert s == 200 and "Kestrel Candles" in page and "simple electronic signature" in page
    assert h.get("X-Robots-Tag", "").startswith("noindex") and "frame-ancestors 'none'" in h.get("Content-Security-Policy", "")
    assert "X-Brand-Id" not in h and "<script" not in page.lower()
    s, page, _ = _form(srv, f"/p/sign/{token}", {"name": "Neha Shah", "email": "neha@kestrel.example"}, headers=CF)
    assert s == 400 and "agree" in page.lower()                                               # no agree box ticked
    s, _, _ = _form(srv, f"/p/sign/{token}", {"name": "Neha Shah", "agree": "on"}, headers={**CF, "Origin": "https://evil.example"})
    assert s == 403                                                                           # another site may not post
    s, _, h = _form(srv, f"/p/sign/{token}", {"name": "Neha Shah", "agree": "on"}, headers={**CF, "Origin": "null"})
    assert s == 303 and h["Location"] == f"/p/sign/{token}"
    assert docs.get(crm, d["id"])["status"] == "signed" and crm.get(lead["id"])["stage"] == "won"
    s, page, _ = _get(srv, f"/p/sign/{token}", headers=CF)
    assert s == 200 and "Signed" in page
    s, rec, h = _get(srv, f"/p/sign/{token}/record", headers=CF)
    assert s == 200 and "attachment" in h.get("Content-Disposition", "") and docs.get(crm, d["id"])["doc_hash"] in rec
    s, _, _ = _get(srv, "/p/sign/" + "b" * 43, headers=CF)
    assert s == 404


# ------------------------------------------------------------------ the access page
def test_access_page_takes_keys_and_never_shows_them(agency, monkeypatch):
    srv = _server(agency, monkeypatch, stub=False)
    access.set_password(agency, PW)
    crm, lead, d, token = _doc_link(agency.parents[1])
    o = onboard.ensure(crm, lead["id"], by="test")
    tok = o["token"]
    s, page, _ = _get(srv, f"/p/onboard/{tok}", headers=CF)
    assert s == 200 and "Meta ads" in page and "Store orders" in page and 'type="password"' in page
    s, page, h = _form(srv, f"/p/onboard/{tok}/orders/shopify_token", {"shop_domain": "kestrel.myshopify.com", "SHOPIFY_ACCESS_TOKEN": SECRET}, headers=CF)
    assert s == 303 and SECRET not in page and SECRET not in json.dumps(h)
    env = (agency.parents[1] / "clients" / o["brand_id"] / ".env").read_text(encoding="utf-8")
    assert f"SHOPIFY_ACCESS_TOKEN={SECRET}" in env
    s, page, _ = _get(srv, f"/p/onboard/{tok}", headers=CF)
    assert SECRET not in page and "Received" in page
    s, page, _ = _form(srv, f"/p/onboard/{tok}/orders/shopify_token", {"shop_domain": "bad domain", "SHOPIFY_ACCESS_TOKEN": SECRET}, headers=CF)
    assert s == 400 and SECRET not in page                                                    # an error never echoes the key
    s, d2, _ = _call(srv, "GET", "/api/desk/crm/onboarding/one?id=" + o["id"])
    assert s == 200 and SECRET not in json.dumps(d2) and "token" not in d2 and d2["has_link"]
    s, d3, _ = _call(srv, "GET", "/api/desk/crm/docs")
    assert all("token" not in x for x in d3["documents"])
    for p in (agency.parents[1] / "agency" / "crm").rglob("*"):
        if p.is_file():
            assert SECRET.encode() not in p.read_bytes(), p


def test_multipart_upload_is_parsed():
    b = "XyZ"
    raw = (f"--{b}\r\nContent-Disposition: form-data; name=\"confirm\"\r\n\r\non\r\n"
           f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"orders.csv\"\r\nContent-Type: text/csv\r\n\r\nid,total\r\n1,500\r\n"
           f"--{b}--\r\n").encode()
    form, files = public.parse_form(raw, f"multipart/form-data; boundary={b}")
    assert form["confirm"] == "on" and files["file"]["filename"] == "orders.csv" and b"1,500" in files["file"]["data"]


def test_too_many_posts_are_slowed():
    for _ in range(30):
        assert public.allowed("198.51.100.4", "post")
    assert not public.allowed("198.51.100.4", "post")
    assert public.allowed("198.51.100.5", "post")


# ------------------------------------------------------------------ webhooks
def test_webhooks_need_keys_and_good_signatures(agency, monkeypatch):
    srv = _server(agency, monkeypatch, stub=False)
    repo = agency.parents[1]
    body = json.dumps({"event": "invitee.created", "payload": {"email": "asha@lumen.example", "name": "Asha Rao",
                       "scheduled_event": {"name": "Discovery", "start_time": "2026-12-10T09:30:00Z"}}}).encode()

    def post(path, raw, headers):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
        c.request("POST", path, body=raw, headers={"Content-Type": "application/json", **headers})
        r = c.getresponse()
        out = (r.status, json.loads(r.read() or b"{}"))
        c.close()
        return out
    s, d = post("/p/hook/calendly", body, {})
    assert s == 403 and "CALENDLY_WEBHOOK_SIGNING_KEY" in d["error"]
    (repo / "agency" / ".env").write_text("CALENDLY_WEBHOOK_SIGNING_KEY=whsec-test-key\nMETA_APP_SECRET=meta-test-secret\n"
                                          "META_WEBHOOK_VERIFY_TOKEN=verify-me\n", encoding="utf-8")
    s, d = post("/p/hook/calendly", body, {"Calendly-Webhook-Signature": "t=1,v1=00"})
    assert s == 403
    t = int(time.time())
    sig = hmac.new(b"whsec-test-key", f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    s, d = post("/p/hook/calendly", body, {"Calendly-Webhook-Signature": f"t={t},v1={sig}"})
    assert s == 200 and d["ok"] and d["status"] == "booked"
    assert CRM(repo).find_match(email="asha@lumen.example")
    s, page, _ = _get(srv, "/p/hook/meta?hub.mode=subscribe&hub.verify_token=verify-me&hub.challenge=12345")
    assert s == 200 and page == "12345"
    s, _, _ = _get(srv, "/p/hook/meta?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=1")
    assert s == 403
    mb = json.dumps({"object": "page", "entry": [{"changes": [{"field": "leadgen", "value": {"leadgen_id": "44444444", "form_id": "1"}}]}]}).encode()
    s, d = post("/p/hook/meta", mb, {"X-Hub-Signature-256": "sha256=" + "0" * 64})
    assert s == 403
    s, d = post("/p/hook/meta", mb, {"X-Hub-Signature-256": "sha256=" + hmac.new(b"meta-test-secret", mb, hashlib.sha256).hexdigest()})
    assert s == 200 and d["leads"] == 1
