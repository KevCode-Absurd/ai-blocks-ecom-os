"""One-tap approvals: email end to end through a local SMTP capture server (nothing leaves this computer), Slack and
WhatsApp payloads and signature checks from recorded fixtures, every decision saved as an owner-labelled eval case,
and the console's Approvals screen API. No network: the only socket is the capture server on 127.0.0.1."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import socketserver
import threading
from email import message_from_bytes, policy
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

import pytest
import yaml

from core.act import approvals, notify
from core.memory.warehouse import connect, init_schema

FIX = Path(__file__).parent / "fixtures" / "approvals"
OWNER = "owner@brand.test"
SECRET = "test-link-secret-not-real"


def _ticket(tid: str, name: str = "Weak prospecting", action: str = "pause") -> dict:
    return {"ticket_id": tid, "level": "campaign", "entity_id": "C-100", "entity_name": name, "action": action,
            "override_allowed": True, "proposed_daily_budget": 0, "current_daily_budget": 5000,
            "evidence": {"margin_mode": "POAS_EXACT", "provenance": {"meta": "real"}, "spend": 42000, "purchases": 3,
                         "roas_window": 1.1, "breakeven_roas": 4.0, "window_days": 7},
            "why": "7-day ROAS 1.10 under break-even 4.00.", "gp_at_stake_per_month": 90000,
            "validator": {"verdict": "PASS", "checks": [{"rule": "R6 signal gate", "status": "PASS", "reason": "signal QA PASS"}]}}


@pytest.fixture()
def brand(tmp_path):
    """A brand folder: approvals.yaml on email, two tickets waiting on the owner, a warehouse with a week of numbers."""
    root = tmp_path / "brand-x"
    (root / "outputs" / "act").mkdir(parents=True)
    tickets = [_ticket("T-A1"), _ticket("T-A2", "Retargeting", "reduce")]
    tickets[1].update(proposed_daily_budget=3000)
    (root / "outputs" / "act" / "tickets.json").write_text(json.dumps(tickets), encoding="utf-8")
    (root / "outputs" / "act" / "daily_run.json").write_text(json.dumps({
        "day": "2026-11-28", "dry_run": True, "goal": {"label": "Profit first"},
        "tickets": [{"ticket_id": t["ticket_id"], "route": "ask_owner", "why": "set to ask every time"} for t in tickets]}),
        encoding="utf-8")
    (root / "approvals.yaml").write_text(yaml.safe_dump({
        "channel": "email", "brand_name": "Brand X", "email_batch": True, "email_to": OWNER, "email_approvers": [OWNER],
        "email_allow_unverified_sender": False, "link_base_url": "https://approvals.brand.test", "link_approvers": [OWNER]}),
        encoding="utf-8")
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    con.execute("CREATE OR REPLACE TABLE main.meta_daily_insights (date DATE, level VARCHAR, entity_id VARCHAR, spend DOUBLE, "
                "purchases DOUBLE, purchase_value DOUBLE)")
    for d in range(21, 28):
        con.execute("INSERT INTO main.meta_daily_insights VALUES (?, 'campaign', 'C-100', 6000, 1, 7000)", [f"2026-11-{d}"])
        con.execute("INSERT INTO main.meta_daily_insights VALUES (?, 'campaign', 'C-200', 4000, 2, 30000)", [f"2026-11-{d}"])
    yield root, con
    con.close()


# ------------------------------------------------------------------ a tiny SMTP capture server on 127.0.0.1
class _SMTP(socketserver.StreamRequestHandler):
    """Just enough SMTP for smtplib: EHLO, MAIL, RCPT, DATA, QUIT. Keeps each message; never relays anything."""

    def _say(self, line: str) -> None:
        self.wfile.write((line + "\r\n").encode())

    def handle(self):
        self._say("220 capture.local ESMTP test")
        mail_from, rcpt = None, []
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            cmd = raw.decode("utf-8", "replace").strip()
            up = cmd.upper()
            if up.startswith(("EHLO", "HELO")):
                self._say("250-capture.local")
                self._say("250 8BITMIME")
            elif up.startswith("MAIL FROM"):
                mail_from = cmd.split(":", 1)[1].strip()
                self._say("250 OK")
            elif up.startswith("RCPT TO"):
                rcpt.append(cmd.split(":", 1)[1].strip())
                self._say("250 OK")
            elif up == "DATA":
                self._say("354 End data with <CR><LF>.<CR><LF>")
                lines = []
                while True:
                    ln = self.rfile.readline()
                    if ln in (b".\r\n", b".\n", b""):
                        break
                    lines.append(ln[1:] if ln.startswith(b"..") else ln)
                self.server.captured.append({"from": mail_from, "to": rcpt, "data": b"".join(lines)})
                self._say("250 OK queued")
            elif up == "QUIT":
                self._say("221 Bye")
                return
            elif up in ("RSET", "NOOP"):
                self._say("250 OK")
            else:
                self._say("502 not here")


@pytest.fixture()
def smtp_capture():
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SMTP)
    srv.daemon_threads = True
    srv.captured = []
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _reply(subject: str, sender: str, text: str) -> bytes:
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Re: " + subject, sender, "agent@brand.test"
    m["Authentication-Results"] = "mx.brand.test; dkim=pass header.i=@brand.test; spf=pass; dmarc=pass header.from=brand.test"
    m.set_content(text + "\n\nOn Fri, the agent wrote:\n> 2 changes for Brand X need your yes.\n")
    return bytes(m)


# ------------------------------------------------------------------ 2. email end to end, no real send
def test_email_batch_goes_through_local_smtp_and_a_reply_approves_once(brand, smtp_capture):
    root, con = brand
    port = smtp_capture.server_address[1]
    env = {"SMTP_URL": f"smtp://127.0.0.1:{port}", "APPROVAL_LINK_SECRET": SECRET}
    tk = json.loads((root / "outputs" / "act" / "tickets.json").read_text(encoding="utf-8"))
    sent = notify.send_batch(root, [(t, "set to ask every time") for t in tk], env, dry_run=False)
    assert sent["sent"] is True and sent["tickets"] == {"1": "T-A1", "2": "T-A2"}

    assert len(smtp_capture.captured) == 1
    cap = smtp_capture.captured[0]
    assert OWNER in cap["to"][0]
    msg = message_from_bytes(cap["data"], policy=policy.default)
    subject = str(msg["Subject"])
    assert re.match(r"^\[AIB [0-9a-f]{8}\.[0-9a-f]{10}\] 2 changes to approve for Brand X$", subject)
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "1. Pause “Weak prospecting”" in body and "2. Lower “Retargeting” from ₹5,000 to ₹3,000 a day" in body
    assert "YES 1 3" in body and "NO 2" in body
    links = re.findall(r"https://approvals\.brand\.test/approve\?t=([A-Za-z0-9_\-]+)", body)
    assert len(links) == 4                                          # approve + reject for each change
    assert {notify.read_link(SECRET, t) for t in links} == {("T-A1", "approved"), ("T-A1", "rejected"),
                                                            ("T-A2", "approved"), ("T-A2", "rejected")}
    assert notify.read_link("another-secret", links[0]) is None

    cfg = notify.load_config(root)
    r = approvals.handle_email_reply(con, root, _reply(subject, f"Owner <{OWNER}>", "YES 1"), cfg, SECRET)
    assert r["ok"] and [x["ticket_id"] for x in r["results"]] == ["T-A1"] and r["still_waiting"] == ["T-A2"]
    ev = con.execute("SELECT event_type, actor, CAST(payload AS VARCHAR) FROM decision_ledger WHERE ticket_id = 'T-A1'").fetchall()
    assert len(ev) == 1 and ev[0][0] == "approved" and ev[0][1] == f"email:{OWNER}"
    assert json.loads(ev[0][2])["channel"] == "email"

    again = approvals.handle_email_reply(con, root, _reply(subject, OWNER, "NO 1"), cfg, SECRET)
    assert again["results"][0]["ok"] is False and again["results"][0]["status"] == 409
    assert "already approved" in again["results"][0]["message"]
    assert con.execute("SELECT COUNT(*) FROM decision_ledger WHERE ticket_id = 'T-A1'").fetchone()[0] == 1
    # a stranger, and a forged subject, are refused before anything is read
    assert approvals.handle_email_reply(con, root, _reply(subject, "evil@other.test", "YES"), cfg, SECRET)["status"] == 403
    forged = re.sub(r"\.([0-9a-f]{10})\]", ".0000000000]", subject)
    assert approvals.handle_email_reply(con, root, _reply(forged, OWNER, "YES"), cfg, SECRET)["status"] == 401


def test_dry_run_batch_never_opens_a_connection(brand, smtp_capture):
    root, _ = brand
    env = {"SMTP_URL": f"smtp://127.0.0.1:{smtp_capture.server_address[1]}", "APPROVAL_LINK_SECRET": SECRET}
    r = notify.send_batch(root, [(_ticket("T-A1"), "ask")], env, dry_run=True)
    assert r["sent"] is False and r["outbox"] and smtp_capture.captured == []


# ------------------------------------------------------------------ 3. every decision becomes an owner-labelled eval case
def test_every_decision_becomes_an_eval_case(brand):
    from core.eval import cases, decision_cases
    root, con = brand
    assert approvals.record(con, "T-A1", "approved", f"email:{OWNER}", "email", why="reply to batch x")["eval_case"]
    r = approvals.record(con, "T-A2", "approved", "owner", "console", edit={"proposed_daily_budget": 3500})
    assert r["ok"] and "with your edit" in r["message"]
    assert approvals.record(con, "T-A2", "rejected", "owner", "console")["status"] == 409   # decided once
    approvals.record(con, "T-ZZ", "approved", "owner", "console")                            # not a known ticket
    approvals.record(con, "T-A1-undo", "approved", "owner", "undo")                          # not a label

    saved = cases.load_cases(root)
    assert [c["ticket_id"] for c in saved] == ["T-A1", "T-A2"]
    a1, a2 = saved
    assert a1["source"] == "owner_label" and a1["expected"]["call"] == "approved" and a1["expected"]["channel"] == "email"
    assert a1["inputs"]["ticket"]["entity_name"] == "Weak prospecting" and "validator" not in a1["inputs"]["ticket"]
    assert a1["inputs"]["signal"] == "PASS"
    n = a1["inputs"]["numbers"]
    assert n["run_day"] == "2026-11-28" and n["account_7d"]["days"] == 7 and n["account_7d"]["spend"] == 70000
    assert n["campaign_7d"]["roas"] == pytest.approx(7000 / 6000, abs=1e-3)
    assert a2["expected"]["call"] == "edited" and a2["expected"]["decision"] == "approved"
    assert a2["expected"]["edit"] == {"proposed_daily_budget": 3500} and a2["title"].startswith("You edited and approved")
    # seeding from the ledger later never adds them twice (same id)
    ledger_ids = {f"owner:{tid}:{seq}" for tid, seq in con.execute(
        "SELECT ticket_id, seq FROM decision_ledger WHERE event_type = 'approved'").fetchall()}
    assert {c["id"] for c in saved} <= ledger_ids
    # the Evals tab count
    assert decision_cases.counts(root) == {"total": 2, "by_call": {"approved": 1, "edited": 1},
                                           "by_channel": {"email": 1, "console": 1}}
    con.close()      # summary reads the warehouse read-only
    s = cases.summary(root)
    assert s["cases"] == 2 and s["by_source"] == {"owner_label": 2} and s["decisions"]["total"] == 2 and s["not_run_yet"] == 2


def test_console_decide_passes_the_edit(brand, monkeypatch):
    from core.console import api
    from core.eval import cases
    root, con = brand
    con.close()
    monkeypatch.setattr(api, "actions", lambda r: {"items": [{"ticket_id": "T-A2"}]})
    r = api.decide(root, "T-A2", "approved", "owner", "", {"proposed_daily_budget": 3600})
    assert r["ok"]
    assert cases.load_cases(root)[0]["expected"]["edit"] == {"proposed_daily_budget": 3600}


# ------------------------------------------------------------------ 4. Slack and WhatsApp, drafted only
def test_slack_block_kit_is_complete(brand):
    c = notify.card(_ticket("T-A1"), "ask")
    s = notify.slack(c, "C0CHANNEL")
    assert s["channel"] == "C0CHANNEL" and s["text"].startswith("Approve?")
    types = [b["type"] for b in s["blocks"]]
    assert types == ["section", "actions", "context"]
    acts = s["blocks"][1]
    assert [e["action_id"] for e in acts["elements"]] == ["aib_approve", "aib_reject", "aib_why"]
    assert [e["text"]["text"] for e in acts["elements"]] == ["Approve", "Reject", "Why"]
    assert all(e["value"] == "T-A1" for e in acts["elements"])
    assert acts["elements"][0]["style"] == "primary" and acts["elements"][1]["style"] == "danger"
    assert set(acts["elements"][0]["confirm"]) == {"title", "text", "confirm", "deny"}
    assert len(s["blocks"][0]["text"]["text"]) <= 3000 and len(acts["block_id"]) <= 255
    after = notify.slack_after(c, "approved", "U0APPROVER")
    assert after["replace_original"] and not any(b["type"] == "actions" for b in after["blocks"])


def _slack_signed(body: bytes, secret: str, ts: int) -> dict:
    sig = "v0=" + hmac.new(secret.encode(), b"v0:" + str(ts).encode() + b":" + body, hashlib.sha256).hexdigest()
    return {"X-Slack-Request-Timestamp": str(ts), "X-Slack-Signature": sig}


def test_slack_signature_fixture(brand):
    root, con = brand
    payload = json.loads((FIX / "slack_block_actions.json").read_text(encoding="utf-8"))
    body = ("payload=" + quote(json.dumps(payload))).encode()
    now = 1764300005
    good = _slack_signed(body, "slack-signing-fixture", now)
    assert approvals.slack_signature_ok("slack-signing-fixture", good, body, now=now)
    assert not approvals.slack_signature_ok("other-secret", good, body, now=now)
    assert not approvals.slack_signature_ok("slack-signing-fixture", good, body + b"x", now=now)          # body changed
    assert not approvals.slack_signature_ok("slack-signing-fixture", good, body, now=now + 301)          # replayed late
    assert not approvals.slack_signature_ok("slack-signing-fixture", {**good, "X-Slack-Request-Timestamp": "abc"}, body, now=now)
    tickets = {"T-FIX-1": _ticket("T-FIX-1")}
    r = approvals.handle_slack(con, body, good, "slack-signing-fixture", ["U0APPROVER"], tickets, now=now)
    assert r["ok"] and r["response_url"].startswith("https://hooks.slack.com/") and r["slack_reply"]["replace_original"]
    assert con.execute("SELECT actor FROM decision_ledger WHERE ticket_id = 'T-FIX-1'").fetchone()[0] == "slack:U0APPROVER"
    assert approvals.handle_slack(con, body, good, "slack-signing-fixture", ["U0OTHER"], tickets, now=now)["status"] == 403


def test_whatsapp_payloads_and_template_fallback(brand):
    root, _ = brand
    c = notify.card(_ticket("T-A1"), "ask")
    w = notify.whatsapp(c, "15551230000")
    btns = w["interactive"]["action"]["buttons"]
    assert w["type"] == "interactive" and w["interactive"]["type"] == "button" and len(btns) == 3
    assert [b["reply"]["id"] for b in btns] == ["approve:T-A1", "reject:T-A1", "why:T-A1"]
    assert all(len(b["reply"]["title"]) <= 20 for b in btns) and len(w["interactive"]["body"]["text"]) <= 1024
    t = notify.whatsapp_template(c, "15551230000")
    assert t["type"] == "template" and t["template"]["name"] == "aib_approval" and t["template"]["language"]["code"] == "en"
    body = next(x for x in t["template"]["components"] if x["type"] == "body")
    assert len(body["parameters"]) == 4 and all("\n" not in p["text"] for p in body["parameters"])
    qr = [x for x in t["template"]["components"] if x["type"] == "button"]
    assert [(x["sub_type"], x["index"], x["parameters"][0]["payload"]) for x in qr] == \
        [("quick_reply", "0", "approve:T-A1"), ("quick_reply", "1", "reject:T-A1")]
    # outside 24 hours the card goes as the template; once the owner writes in, reply buttons
    assert not notify.whatsapp_window_open(root)
    assert notify.whatsapp_pick(c, "1", notify.whatsapp_window_open(root))["type"] == "template"
    fx = (FIX / "whatsapp_button_reply.json").read_bytes()
    assert approvals.note_whatsapp_inbound(root, fx)
    assert notify.whatsapp_window_open(root, now=1764300000 + 3600)
    assert not notify.whatsapp_window_open(root, now=1764300000 + 25 * 3600)
    # send() in dry run writes the picked form to the outbox and sends nothing
    (root / "approvals.yaml").write_text(yaml.safe_dump({"channel": "whatsapp"}), encoding="utf-8")
    called = []
    r = notify.send(root, _ticket("T-A1"), "ask", {"WHATSAPP_OWNER_NUMBER": "1"}, dry_run=True, post=lambda *a: called.append(a))
    assert r == {"channel": "whatsapp", "sent": False, "outbox": True} and called == []
    assert json.loads((root / "outputs" / "act" / "outbox" / "T-A1.whatsapp.json").read_text(encoding="utf-8"))["type"] == "template"


def test_whatsapp_signature_fixtures(brand):
    _, con = brand
    owner_hash = approvals.hashed("+1 555 123 0000")
    for name, tid, decision in (("whatsapp_button_reply.json", "T-FIX-2", "approved"), ("whatsapp_template_reply.json", "T-FIX-3", "rejected")):
        body = (FIX / name).read_bytes()
        sig = {"X-Hub-Signature-256": "sha256=" + hmac.new(b"wa-app-secret-fixture", body, hashlib.sha256).hexdigest()}
        assert approvals.whatsapp_signature_ok("wa-app-secret-fixture", sig, body)
        assert not approvals.whatsapp_signature_ok("other", sig, body)
        assert not approvals.whatsapp_signature_ok("wa-app-secret-fixture", sig, body.replace(b"T-FIX", b"T-FAX"))
        assert approvals.handle_whatsapp(con, body, {"X-Hub-Signature-256": "sha256=00"}, "wa-app-secret-fixture", [owner_hash], {})["status"] == 401
        assert approvals.handle_whatsapp(con, body, sig, "wa-app-secret-fixture", ["not-this-number"], {})["status"] == 403
        r = approvals.handle_whatsapp(con, body, sig, "wa-app-secret-fixture", [owner_hash], {})
        assert r["ok"], r
        got = con.execute("SELECT event_type, actor FROM decision_ledger WHERE ticket_id = ?", [tid]).fetchone()
        assert got[0] == decision and got[1].startswith("whatsapp:") and "5551230000" not in got[1]


# ------------------------------------------------------------------ 1. the console's Approvals screen
def test_approvals_screen_api_and_test_email(brand, monkeypatch):
    from core.console import approvals_screen as scr
    root, con = brand
    approvals.record(con, "T-A1", "rejected", f"email:{OWNER}", "email", why="not in a sale week")
    con.close()
    (root / ".env").write_text("AGENT_EMAIL=agent@brand.test\nAPPROVAL_LINK_SECRET=abc\n", encoding="utf-8")
    d = scr.overview(root)
    assert d["channel"] == "email" and d["channel_label"] == "Email" and d["send"] is False and d["dry_run"] is True
    blob = json.dumps(d, ensure_ascii=False)
    assert '"abc"' not in blob and "=abc" not in blob
    assert "agent@brand.test" not in blob and OWNER not in blob            # values and addresses stay out
    env = {r["name"]: r["set"] for r in d["env"] if r["channel"] == "email"}
    assert env["AGENT_EMAIL"] and not env["AGENT_EMAIL_APP_PASSWORD"] and env["APPROVAL_LINK_SECRET"]
    assert d["approvers"]["email"] == ["o***@brand.test"]
    assert [p["ticket_id"] for p in d["pending"]] == ["T-A2"]                 # T-A1 is decided
    pv = d["pending"][0]["previews"]
    assert set(pv) == {"email", "slack", "whatsapp", "whatsapp_template", "teams"}
    tok = re.search(r"approve\?t=([A-Za-z0-9_\-]+)", pv["email"]["body"]).group(1)
    assert notify.read_link(SECRET, tok) is None and notify.read_link("abc", tok) is None   # preview links approve nothing
    assert d["batch_preview"]["subject"].endswith("1 change to approve for Brand X")
    assert d["history"][0]["decision"] == "rejected" and d["history"][0]["by"] == "email:o***@brand.test"
    assert d["history"][0]["eval_case"] is True and d["eval"]["total"] == 1
    assert {"email", "slack", "whatsapp", "teams", "expose"} <= set(d["checklists"])
    assert any("cloudflared" in (s.get("code") or "") for s in d["checklists"]["expose"])

    r = scr.test_email(root, "owner")
    assert r["sent"] is False and r["rendered"] and r["outbox"].startswith("test_") and "Nothing was sent" in r["why"]
    assert "Retargeting" in r["email"]["body"] and r["email"]["to"] == "o***@brand.test"
    f = scr.outbox_file(root, r["outbox"])
    assert f["content"]["sent"] is False and f["content"]["to"] == "o***@brand.test"
    assert any(x["name"] == r["outbox"] and x["kind"] == "test email" for x in scr.overview(root)["outbox"])
    with pytest.raises(ValueError):
        scr.outbox_file(root, "../approvals.yaml")
    assert scr.outbox_file(root, "nope.json") is None

    # with sending on, the same button goes through notify.send_test (here a fake SMTP: nothing real is sent)
    monkeypatch.setattr(scr, "_switches", lambda r: {"send": True, "dry_run": True})
    got = []
    r = scr.test_email(root, "owner", smtp=lambda e, c, m: got.append(m) or {"ok": True})
    assert r["sent"] is True and got and got[0]["subject"].startswith("Test from your media buyer")


def test_approvals_route_is_in_post_roles():
    from core.console import access
    assert access.needed("approvals/test_email", {}) == "editor"
