"""The agency CRM (core/crm, PRD-11) on a temp install: leads and the change log, intake (CSV, Calendly, Google Calendar
ICS, Meta lead forms), dedupe by email then domain, transcripts and the call reading, proposals and the simple
e-signature, the onboarding page that writes keys only to the client's .env, Create client, the access checklist and
the pack wall. Names are made up. Never touches a real brand or the real agency/ folder."""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from core.crm import calls, docs, envfile, install_mode, intake, onboard
from core.crm.checklist import access_checklist
from core.crm.store import CRM

SECRET = "shpat_FAKE0123456789abcdefTEST"
META_TOKEN = "EAAB_FAKE_TOKEN_0123456789_TEST"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from core.pack import __main__ as cli
    (tmp_path / "clients").mkdir()
    (tmp_path / "agency").mkdir()
    (tmp_path / "agency" / "brands.yaml").write_text("version: 1\nmode: agency\nbrands: []\n", encoding="utf-8")
    monkeypatch.setattr(cli, "REPO", tmp_path)
    monkeypatch.setattr(cli, "CLIENTS", tmp_path / "clients")
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    return tmp_path


@pytest.fixture
def crm(repo):
    c = CRM(repo)
    c.set_settings({"agency_name": "North Media", "agency_email": "team@northmedia.example", "meta_business_id": "1234567890",
                    "public_url": "https://crm.northmedia.example", "currency": "INR", "high_value_at": 100000}, by="test")
    return c


def _db_text(repo: Path) -> str:
    """Everything in the CRM database, as one string (to prove a key never landed there)."""
    con = sqlite3.connect(repo / "agency" / "crm" / "crm.sqlite")
    out = []
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        for row in con.execute(f"SELECT * FROM {t}"):   # noqa: S608 (table names from sqlite_master)
            out.append(json.dumps(row, default=str))
    con.close()
    return "\n".join(out)


# ------------------------------------------------------------------ mode and storage
def test_install_mode_reads_profile_then_brands_yaml(tmp_path):
    assert install_mode(tmp_path) == "founder"
    (tmp_path / "agency").mkdir()
    (tmp_path / "agency" / "brands.yaml").write_text("mode: agency\n", encoding="utf-8")
    assert install_mode(tmp_path) == "agency"
    (tmp_path / "agency" / "profile.yaml").write_text("who: owner\n", encoding="utf-8")
    assert install_mode(tmp_path) == "founder"


def test_crm_lives_in_agency_crm_and_git_ignores_it(crm, repo):
    assert (repo / "agency" / "crm" / "crm.sqlite").exists()
    gi = (Path(__file__).resolve().parents[2] / ".gitignore").read_text(encoding="utf-8")
    assert "/agency/crm/" in gi


def test_no_pack_ever_carries_the_crm():
    from core.pack.bundle import GENERIC_NEVER
    for p in ("agency/crm/crm.sqlite", "agency/crm/files/signed/D1.html", "agency/crm", "clients/x/crm.sqlite", "x.sqlite-wal"):
        assert any(rx.search(p) for rx in GENERIC_NEVER), p


# ------------------------------------------------------------------ leads, dedupe, the log
def test_add_merges_by_email_then_domain(crm):
    a, merged = crm.add_lead({"brand_name": "Lumen Skin", "email": "Asha@LumenSkin.example", "deal_value": 80000}, by="test")
    assert not merged and a["email"] == "asha@lumenskin.example" and a["domain"] == "lumenskin.example"
    b, merged = crm.add_lead({"brand_name": "Lumen", "email": "asha@lumenskin.example", "phone": "+91 90000 00000"}, by="test")
    assert merged and b["id"] == a["id"] and b["brand_name"] == "Lumen Skin" and b["phone"]   # fills blanks, keeps names
    c, merged = crm.add_lead({"brand_name": "Lumen Skin Co", "email": "ravi@lumenskin.example"}, by="test")
    assert merged and c["id"] == a["id"]                                                       # same business domain
    d, merged = crm.add_lead({"brand_name": "Free mail", "email": "someone@gmail.com"}, by="test")
    e, merged2 = crm.add_lead({"brand_name": "Other free mail", "email": "other@gmail.com"}, by="test")
    assert not merged2 and d["id"] != e["id"]                                                  # gmail.com is not a business
    assert len(crm.leads()) == 3


def test_stage_moves_are_logged_and_the_chain_holds(crm, repo):
    lead, _ = crm.add_lead({"brand_name": "Kestrel Candles", "email": "hi@kestrel.example"}, by="test")
    crm.update_lead(lead["id"], {"stage": "discovery", "hot": True, "next_action": "Send audit",
                                 "next_action_date": (date.today() - timedelta(days=1)).isoformat()}, by="asha")
    d = crm.detail(lead["id"])
    assert any(a["kind"] == "stage" for a in d["activities"])
    assert crm.verify_log()["ok"]
    assert [x["id"] for x in crm.leads(quick="overdue")] == [lead["id"]]
    assert [x["id"] for x in crm.leads(quick="hot")] == [lead["id"]]
    with pytest.raises(ValueError):
        crm.update_lead(lead["id"], {"stage": "maybe"}, by="test")
    con = sqlite3.connect(repo / "agency" / "crm" / "crm.sqlite")
    con.execute("UPDATE events SET detail='{\"x\":1}' WHERE seq=(SELECT min(seq) FROM events)")
    con.commit()
    con.close()
    assert not crm.verify_log()["ok"]                                                          # an edited old line shows


def test_today_groups_follow_ups_and_calls(crm):
    t = date.today()
    late, _ = crm.add_lead({"brand_name": "Late Co", "email": "a@late.example", "next_action": "Chase", "next_action_date": (t - timedelta(days=2)).isoformat()}, by="test")
    due, _ = crm.add_lead({"brand_name": "Due Co", "email": "a@due.example", "next_action": "Call", "next_action_date": t.isoformat(), "deal_value": 50000}, by="test")
    crm.add_call(due["id"], f"{t.isoformat()}T15:00", None, "Discovery", "manual", None, "booked", None, by="test")
    day = crm.today()
    assert [x["lead_id"] for x in day["overdue"]] == [late["id"]]
    assert [x["lead_id"] for x in day["today"]] == [due["id"]]
    assert day["numbers"]["calls_today"] == 1 and day["numbers"]["pipeline_value"] == 50000
    assert crm.get(due["id"])["stage"] == "booked"                                             # a booked call moves a new lead


# ------------------------------------------------------------------ intake
def test_csv_import_with_aliases_and_errors(crm):
    text = "Company,Name,E-mail,Monthly value,Next step date,Source\nLumen Skin,Asha,asha@lumen.example,\"1,20,000\",03/12/2026,Referral\n" \
           "Oak Coffee,Ravi,ravi@oak.example,,2026-12-09,website\nBad Row,,not-an-email,,,\n"
    r = intake.import_csv(crm, text, by="test")
    assert r["added"] == 2 and r["errors"]
    lumen = crm.get(crm.find_match(email="asha@lumen.example"))
    assert lumen["deal_value"] == 120000 and lumen["source"] == "referral"
    again = intake.import_csv(crm, text, by="test")
    assert again["added"] == 0 and again["merged"] == 2


def test_calendly_webhook_and_csv(crm):
    body = {"event": "invitee.created", "payload": {"email": "asha@lumen.example", "name": "Asha Rao", "uri": "https://api.calendly.com/inv/1",
            "scheduled_event": {"name": "Discovery call", "start_time": "2026-12-10T09:30:00.000000Z", "end_time": "2026-12-10T10:00:00.000000Z"},
            "questions_and_answers": [{"question": "Brand name", "answer": "Lumen Skin"}, {"question": "Website", "answer": "lumen.example"}]}}
    r = intake.apply_calendly(crm, body, by="test")
    assert r["ok"] and r["status"] == "booked"
    lead = crm.get(r["lead"])
    assert lead["brand_name"] == "Lumen Skin" and lead["stage"] == "booked" and lead["source"] == "calendly"
    assert len(crm.calls(lead["id"])) == 1
    r2 = intake.apply_calendly(crm, body, by="test")                                         # the same booking twice: one call
    assert len(crm.calls(lead["id"])) == 1 and r2["lead"] == lead["id"]
    no = intake.apply_calendly(crm, {"event": "invitee_no_show.created", "payload": {"invitee": "https://api.calendly.com/inv/1"}}, by="test")
    assert no["ok"] and crm.calls(lead["id"])[0]["status"] == "no_show"
    assert [x["id"] for x in crm.leads(quick="no_show")] == [lead["id"]]
    csv_text = "Invitee Name,Invitee Email,Event Type Name,Start Date & Time,End Date & Time,Canceled\n" \
               "Ravi K,ravi@oak.example,Discovery call,2026-12-11 14:00,2026-12-11 14:30,false\n"
    c = intake.import_calendly_csv(crm, csv_text, by="test")
    assert c["added"] == 1 and c["calls"] == 1


def test_calendly_signature(crm):
    raw = b'{"event":"invitee.created"}'
    key = "calendly-test-key"
    t = int(time.time())
    sig = hmac.new(key.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    assert intake.calendly_signature_ok(raw, f"t={t},v1={sig}", key)
    assert not intake.calendly_signature_ok(raw, f"t={t},v1={'0' * 64}", key)
    assert not intake.calendly_signature_ok(raw, f"t={t - 4000},v1={sig}", key)                # too old
    assert not intake.calendly_signature_ok(raw, None, key)


ICS = """BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:ev1@google.com\r\nDTSTART:{d}T090000Z\r\nDTEND:{d}T093000Z\r
SUMMARY:Intro call: Kestrel Candles\r\nORGANIZER;CN=Me:mailto:me@northmedia.example\r
ATTENDEE;CN=Me;PARTSTAT=ACCEPTED:mailto:me@northmedia.example\r\nATTENDEE;CN=Neha;PARTSTAT=ACCEPTED:mailto:neha@kestrel.ex\r
 ample\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nUID:ev2@google.com\r\nDTSTART:{d}T110000Z\r\nSUMMARY:Team standup\r
ORGANIZER:mailto:me@northmedia.example\r\nATTENDEE:mailto:ravi@northmedia.example\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"""


def test_google_calendar_ics_makes_leads_only_for_outside_guests(crm):
    d = (date.today() + timedelta(days=3)).strftime("%Y%m%d")
    r = intake.import_ics(crm, ICS.format(d=d), by="test")
    assert r["events"] == 2 and r["added"] == 1 and r["calls"] == 1
    lead = crm.get(crm.find_match(email="neha@kestrel.example"))                               # folded line joined back
    assert lead["source"] == "google_calendar"
    again = intake.import_ics(crm, ICS.format(d=d), by="test")
    assert again["added"] == 0 and len(crm.calls(lead["id"])) == 1


def test_ics_feed_is_https_only():
    with pytest.raises(ValueError):
        intake.fetch_ics("http://calendar.example/basic.ics")
    with pytest.raises(ValueError):
        intake.fetch_ics("file:///etc/passwd")


def test_meta_lead_csv_utf16_and_webhook(crm):
    text = "id\tcreated_time\tad_name\tform_name\tfull_name\temail\tphone_number\tcompany_name\twebsite\n" \
           "l:111\t2026-12-01T10:00:00+0530\tAd A\tAgency form\tMeera S\tmeera@oakcoffee.example\t+919999900000\tOak Coffee\toakcoffee.example\n"
    r = intake.import_meta_csv(crm, intake.read_text(text.encode("utf-16")), by="test")
    assert r["added"] == 1
    lead = crm.get(crm.find_match(email="meera@oakcoffee.example"))
    assert lead["source"] == "meta_ad" and lead["brand_name"] == "Oak Coffee"
    hook = {"object": "page", "entry": [{"changes": [{"field": "leadgen", "value": {"leadgen_id": "22222222", "form_id": "9"}}]}]}
    waiting = intake.apply_meta_webhook(crm, hook, by="test", fetch=None)
    assert waiting["waiting"] == 1 and len(waiting["leads"]) == 1                             # no token: a placeholder waits
    assert crm.get(waiting["leads"][0])["brand_name"].startswith("Meta lead")
    seen = []

    def fake_fetch(lid):
        seen.append(lid)
        return {"id": lid, "created_time": "2026-12-02T10:00:00+0000",
                "field_data": [{"name": "full_name", "values": ["Tara P"]}, {"name": "email", "values": ["tara@pinepaper.example"]},
                               {"name": "company_name", "values": ["Pine Paper"]}]}
    got = intake.apply_meta_webhook(crm, hook, by="test", fetch=fake_fetch)
    assert seen == ["22222222"] and got["leads"] == waiting["leads"]                         # the same lead, filled in
    filled = crm.get(got["leads"][0])
    assert filled["brand_name"] == "Pine Paper" and filled["email"] == "tara@pinepaper.example"


def test_meta_signature():
    raw = b'{"object":"page"}'
    sig = "sha256=" + hmac.new(b"app-secret", raw, hashlib.sha256).hexdigest()
    assert intake.meta_signature_ok(raw, sig, "app-secret")
    assert not intake.meta_signature_ok(raw, sig, "other")
    assert not intake.meta_signature_ok(raw, None, "app-secret")


# ------------------------------------------------------------------ calls
VTT = """WEBVTT

00:00:01.000 --> 00:00:04.000
<v Asha>We spend about 3 lakh a month on Meta and ROAS keeps dropping.

00:00:05.000 --> 00:00:09.000
<v Me>What happens if we fix the creative first?

00:00:10.000 --> 00:00:14.000
<v Asha>Our worry is the price, it feels expensive. I make the call with my cofounder.

00:00:15.000 --> 00:00:18.000
<v Me>Next step: I will send the audit by Friday.
"""


def test_vtt_and_fireflies_parse():
    t = calls.parse_transcript(VTT, "auto", "")
    assert t["source"] == "vtt" and "Asha: We spend about 3 lakh" in t["text"] and "-->" not in t["text"]
    ff = {"id": "ff1", "title": "Discovery", "date": 1764835200000, "participants": ["asha@lumen.example"],
          "sentences": [{"speaker_name": "Asha", "text": "Budget is 2 lakh a month."}, {"speaker_name": "Me", "text": "Great."}]}
    t2 = calls.parse_transcript(json.dumps({"data": {"transcript": ff}}), "auto", "")
    assert t2["source"] == "fireflies" and t2["external_id"] == "fireflies:ff1" and "Asha: Budget is 2 lakh" in t2["text"]


def test_rules_reading_and_tags_land_on_the_lead(crm):
    lead, _ = crm.add_lead({"brand_name": "Lumen Skin", "email": "asha@lumen.example"}, by="test")
    tx = crm.add_transcript(lead["id"], calls.parse_transcript(VTT)["text"], "vtt", "Discovery", by="test")
    a = calls.analyse(None, crm.transcript(tx["id"])["text"], lead)          # ECOMOS_AI_OFF=1 in tests: the rules run
    assert a["method"] == "rules" and a["pains"] and a["objections"] and "audit" in a["next_step"].lower()
    assert a["budget"]["amount"] == 300000 and 5 <= a["fit_score"] <= 95 and a["tags"]
    crm.save_analysis(tx["id"], a, "rules", by="test")
    assert set(a["tags"]) <= set(crm.get(lead["id"])["tags"])


def test_model_reading_uses_the_plan_and_coerces(crm, monkeypatch):
    from core.crm import calls as cm
    lead, _ = crm.add_lead({"brand_name": "Lumen Skin", "email": "asha@lumen.example"}, by="test")
    monkeypatch.setattr("core.engine.ai_writer.ai_on", lambda *a, **k: True)
    got = {}

    def fake_complete(root, task, *a, **k):
        got["task"] = task
        return {"ok": True, "model": "claude-sonnet", "text": json.dumps({"summary": "Good fit.", "pains": ["ROAS down"], "objections": [], "budget": {"said": "3L", "amount": 300000},
                                    "next_step": "Audit", "fit_score": 140, "tags": ["High budget", "high budget", "x" * 80]})}
    monkeypatch.setattr("core.models.complete", fake_complete)
    a = cm.analyse(Path("."), "Asha: we spend 3 lakh", lead)
    assert got["task"] == "sales_calls" and a["method"] == "claude"
    assert a["fit_score"] == 100 and a["tags"][0] == "high-budget" and len(a["tags"]) == 2 and all(len(t) <= 40 for t in a["tags"])


def test_sales_calls_task_stays_on_the_plan():
    from core import models
    t = models.TASKS["sales_calls"]
    assert t.get("claude_only") is True


# ------------------------------------------------------------------ proposals, contracts, e-sign
def _signed_contract(crm):
    lead, _ = crm.add_lead({"brand_name": "Kestrel Candles", "contact_name": "Neha Shah", "email": "neha@kestrel.example",
                            "website": "kestrel.example", "deal_value": 90000}, by="test")
    d = docs.create(crm, lead["id"], "contract", fields={"scope": "- Meta ads\n- Weekly review", "fee": "₹90,000", "start_date": "2026-12-15"}, by="test")
    assert d["status"] == "draft" and "missing" in d
    d = docs.update(crm, d["id"], {"situation": "Spend 3L a month."}, by="test")
    link = docs.issue_link(crm, d["id"], "https://crm.northmedia.example", by="test")
    token = link["link"].rsplit("/", 1)[1]
    return lead, d, link, token


def test_signing_link_freezes_the_document_and_signs_once(crm):
    lead, d, link, token = _signed_contract(crm)
    assert link["link"].startswith("https://crm.northmedia.example/p/sign/") and not link["local_only"]
    assert "Neha" in link["message"] and link["link"] in link["message"]
    assert all("token" not in x for x in docs.documents(crm))                                 # the console never lists a token
    with pytest.raises(ValueError):
        docs.update(crm, d["id"], {"fee": "₹1"}, by="test")                                    # frozen once sent
    with pytest.raises(ValueError):
        docs.sign(crm, token, "N", True, "203.0.113.9")                                       # a full name
    with pytest.raises(ValueError):
        docs.sign(crm, token, "Neha Shah", False, "203.0.113.9")                              # the agree box
    r = docs.sign(crm, token, "Neha Shah", True, "203.0.113.9", "neha@kestrel.example", "TestAgent/1")
    got = docs.get(crm, d["id"])
    assert got["status"] == "signed" and got["signer_name"] == "Neha Shah" and got["record_hash"] == r["record_hash"]
    rec = (crm.dir / "files" / "signed" / f"{d['id']}.html").read_text(encoding="utf-8")
    assert got["doc_hash"] in rec and "203.0.113.9" not in rec and docs.ip_hash(crm, "203.0.113.9") in rec
    assert hashlib.sha256(rec.encode()).hexdigest() == r["record_hash"]
    assert crm.get(lead["id"])["stage"] == "won"
    assert r["onboard_token"]                                                                  # a contract opens onboarding
    with pytest.raises(ValueError):
        docs.sign(crm, token, "Neha Shah", True, "203.0.113.9")
    with pytest.raises(ValueError):
        crm.delete_lead(lead["id"], by="test")                                                 # signed papers keep the lead


def test_expired_and_void_links(crm):
    crm.set_settings({"public_url": ""}, by="test")
    lead, _ = crm.add_lead({"brand_name": "Oak Coffee", "contact_name": "Ravi", "email": "ravi@oak.example"}, by="test")
    d = docs.create(crm, lead["id"], "proposal", fields={"situation": "x", "scope": "y", "fee": "1", "start_date": "2026-12-15"}, by="test")
    tok = docs.issue_link(crm, d["id"], "", by="test", days=1)
    assert tok["local_only"]
    token = tok["link"].rsplit("/", 1)[1]
    with crm.db() as con:
        con.execute("UPDATE documents SET expires_at='2000-01-01T00:00:00' WHERE id=?", (d["id"],))
    with pytest.raises(ValueError, match="expired"):
        docs.sign(crm, token, "Ravi Kumar", True, "1.2.3.4")
    docs.void(crm, d["id"], by="test")
    with pytest.raises(PermissionError):
        docs.sign(crm, token, "Ravi Kumar", True, "1.2.3.4")


def test_markdown_is_escaped(crm):
    html_out = docs.md_html("# Hi\n\n<script>alert(1)</script> **bold**\n\n- a\n- b")
    assert "<script>" not in html_out and "&lt;script&gt;" in html_out and "<strong>bold</strong>" in html_out and "<li>a</li>" in html_out


# ------------------------------------------------------------------ onboarding, keys, Create client
def _ready_onboarding(crm, repo):
    lead, d, link, token = _signed_contract(crm)
    o = onboard.ensure(crm, lead["id"], by="test")
    tok = o["token"]
    onboard.submit(crm, tok, "meta", "token", {"ad_account_id": "act_1234567890", "META_ACCESS_TOKEN": META_TOKEN})
    onboard.submit(crm, tok, "orders", "shopify_token", {"shop_domain": "kestrel.myshopify.com", "SHOPIFY_ACCESS_TOKEN": SECRET})
    onboard.submit(crm, tok, "costs", "upload", {}, {"file": {"filename": "costs.csv", "data": b"sku,cost\nA,100\n"}})
    return lead, onboard.get(crm, o["id"])


def test_keys_go_only_to_the_client_env(crm, repo):
    lead, o = _ready_onboarding(crm, repo)
    env = (repo / "clients" / o["brand_id"] / ".env").read_text(encoding="utf-8")
    assert f"SHOPIFY_ACCESS_TOKEN={SECRET}" in env and f"META_ACCESS_TOKEN={META_TOKEN}" in env
    db = _db_text(repo)
    assert SECRET not in db and META_TOKEN not in db                                          # never in the CRM
    assert "SHOPIFY_ACCESS_TOKEN" in db                                                       # only the key's name
    assert o["ready"] and not o["minimum_missing"]
    for p in (repo / "agency" / "crm").rglob("*"):
        if p.is_file():
            assert SECRET.encode() not in p.read_bytes(), p
    assert (repo / "clients" / o["brand_id"] / "inputs" / "onboarding").is_dir()             # costs are not orders


def test_submit_checks_input(crm, repo):
    lead, _ = crm.add_lead({"brand_name": "Pine Paper", "email": "a@pinepaper.example"}, by="test")
    o = onboard.ensure(crm, lead["id"], by="test")
    with pytest.raises(ValueError):
        onboard.submit(crm, o["token"], "meta", "partner", {"ad_account_id": "act_123"})      # needs the confirm box too
    with pytest.raises(ValueError):
        onboard.submit(crm, o["token"], "orders", "shopify_token", {"shop_domain": "x.myshopify.com", "SHOPIFY_ACCESS_TOKEN": "a\nB=1"})
    with pytest.raises(PermissionError):
        onboard.submit(crm, "not-a-real-token-000000000000", "meta", "partner", {})
    with pytest.raises(ValueError):
        onboard.set_status(crm, o["id"], "meta", "not_needed", by="test")
    assert onboard.set_status(crm, o["id"], "klaviyo", "not_needed", by="test")["done"] == 1


def test_create_client_makes_the_brand_and_keeps_the_active_one(crm, repo):
    from core.pack.agency import Agency
    from core.pack import setup
    setup.make_brand(setup.Namespace(who="agency", agency_name="North Media", brand_name="House Brand", brand_id="house-brand", store="shopify",
                                     orders="export", currency="INR", account="", website="", market="india_prepaid", cod=None,
                                     agent="d2c-meta-media-buyer", yes=True), repo=repo)
    assert Agency(repo).active() == "house-brand"
    lead, o = _ready_onboarding(crm, repo)
    with pytest.raises(ValueError):
        onboard.create_client(crm, onboard.ensure(crm, crm.add_lead({"brand_name": "Not Ready", "email": "x@notready.example"}, by="t")[0]["id"])["id"])
    r = onboard.create_client(crm, o["id"], by="test")
    ws = repo / "clients" / o["brand_id"]
    assert r["ok"] and ws.is_dir() and Agency(repo).active() == "house-brand"
    assert o["brand_id"] in Agency(repo).ids()
    conn = yaml.safe_load((ws / "connections.yaml").read_text(encoding="utf-8"))
    assert conn["meta"]["account_id"] == "act_1234567890" and conn["meta"]["route"] == "api"
    assert conn["store"]["route"] == "shopify_api" and conn["store"]["domain"] == "kestrel.myshopify.com"
    env = (ws / ".env").read_text(encoding="utf-8")
    assert f"SHOPIFY_ACCESS_TOKEN={SECRET}" in env                                            # make_brand kept the keys
    assert crm.get(lead["id"])["client_brand_id"] == o["brand_id"]
    c = r["checklist"]
    assert {i["id"] for i in c["items"]} >= {"meta", "orders", "costs", "warehouse", "claude", "password"}
    assert next(i for i in c["items"] if i["id"] == "meta")["status"] == "ok"
    assert SECRET not in json.dumps(c) and META_TOKEN not in json.dumps(c)
    with pytest.raises(ValueError):
        onboard.create_client(crm, o["id"], by="test")


# ------------------------------------------------------------------ the checklist on its own
def test_checklist_reads_state_and_never_keys(tmp_path):
    ws = tmp_path / "clients" / "lumen-skin"
    ws.mkdir(parents=True)
    (ws / "workspace.yaml").write_text("name: Lumen Skin\n", encoding="utf-8")
    c = access_checklist(ws, "founder")
    assert not c["ready"] and c["next"]["id"] == "meta"
    (ws / ".env").write_text(f"META_ACCESS_TOKEN={META_TOKEN}\n", encoding="utf-8")
    (ws / "connections.yaml").write_text("meta:\n  account_id: act_1\n  route: api\n", encoding="utf-8")
    c = access_checklist(ws, "founder")
    assert next(i for i in c["items"] if i["id"] == "meta")["status"] == "ok"
    assert META_TOKEN not in json.dumps(c)
    assert any(i["id"] == "founder" for i in c["items"])                                     # founder installs see the money view


def test_envfile_writes_atomically_and_reports_names(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# keep\nOTHER=1\nKEY_A=old\n", encoding="utf-8")
    assert envfile.set_keys(p, {"KEY_A": "new-value-1", "KEY_B": "value-2"}) == ["KEY_A", "KEY_B"]
    text = p.read_text(encoding="utf-8")
    assert "# keep" in text and "OTHER=1" in text and "KEY_A=new-value-1" in text and "KEY_B=value-2" in text and "old" not in text
    assert envfile.present(p, ["KEY_A", "NOPE"]) == {"KEY_A": True, "NOPE": False}
    with pytest.raises(ValueError):
        envfile.set_keys(p, {"bad key": "x"})


def test_change_log_never_holds_values(crm):
    lead, _ = crm.add_lead({"brand_name": "Lumen Skin", "email": "asha@lumen.example"}, by="test")
    crm.set_settings({"public_url": "https://crm.northmedia.example"}, by="test")
    o = onboard.ensure(crm, lead["id"], by="test")
    onboard.submit(crm, o["token"], "klaviyo", "key", {"KLAVIYO_PRIVATE_API_KEY": "pk_FAKE0000000000TEST"})
    ev = json.dumps(crm.events(None, 500))
    assert "pk_FAKE0000000000TEST" not in ev and o["token"] not in ev
